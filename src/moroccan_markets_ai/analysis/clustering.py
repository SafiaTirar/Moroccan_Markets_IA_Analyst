"""Clustering KMeans des sociétés (phase 3), sans imputation.

Le code est générique : les variables et les secteurs exclus sont des
paramètres, pour pouvoir relancer l'analyse quand l'entrepôt grossira.

Règles :

* une observation = une société, une année, un périmètre ; elle n'est retenue
  que si **toutes** les variables existent (aucune imputation) ;
* aucun ratio de croissance n'est utilisé ;
* les variables sont standardisées (``StandardScaler``), puis
  ``KMeans(n_init=10, random_state=42)`` est testé pour k = 2 .. min(5, n − 1) ;
* le k retenu a le meilleur score de silhouette ; en cas d'égalité, le plus
  petit k ; sous 0,5, la structure en groupes est jugée peu nette ;
* les centres des groupes sont exprimés en unités réelles (%, millions de MAD)
  et servent à nommer les groupes.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

from moroccan_markets_ai.analysis.dataset import INDICATOR_LABELS
from moroccan_markets_ai.analysis.ratios import DEFINITIONS_BY_CODE

LOG_TOTAL = "LOG_TOTAL_BALANCE_SHEET"
TOTAL_TERMS = ("TOTAL_ASSETS", "TOTAL_LIABILITIES_AND_EQUITY")
BALANCE_SHEET_FEATURES = ("EQUITY_RATIO", LOG_TOTAL)
CLEAR_STRUCTURE_THRESHOLD = 0.5
MAX_K = 5
RANDOM_STATE = 42
N_INIT = 10
KEYS = ["company_id", "issuer", "sector", "accounting_perimeter", "observation_year"]

FEATURE_LABELS = {
    LOG_TOTAL: "Total du bilan (M MAD)",
    **{code: d.label for code, d in DEFINITIONS_BY_CODE.items()},
}


@dataclass(frozen=True)
class Features:
    """Observations complètes (une ligne par société-année) et sociétés exclues."""

    values: pd.DataFrame  # index = étiquette « Sothema 2025 », colonnes = variables
    meta: pd.DataFrame  # mêmes lignes : société, secteur, périmètre, année
    excluded: pd.DataFrame  # société, raison


@dataclass(frozen=True)
class ClusteringResult:
    scores: pd.DataFrame  # k, silhouette
    best_k: int
    best_score: float
    clear_structure: bool
    labels: pd.Series  # étiquette d'observation → numéro de groupe (1, 2, …)
    centers: pd.DataFrame  # un groupe par ligne, en unités réelles
    names: dict[int, str]

    def members(self) -> dict[int, list[str]]:
        return {
            group: sorted(self.labels[self.labels == group].index)
            for group in sorted(self.names)
        }

    def verdict(self) -> str:
        score = f"{self.best_score:.2f}".replace(".", ",")
        if self.clear_structure:
            return (
                f"k = {self.best_k} (silhouette {score}) : structure en groupes nette."
            )
        return (
            f"k = {self.best_k} (silhouette {score} < 0,5) : "
            "la structure en groupes est peu nette."
        )


def display_name(issuer: str) -> str:
    """« SOTHEMA » → « Sothema » ; les noms déjà en casse mixte sont gardés."""
    return issuer.title() if issuer.isupper() else issuer


def balance_sheet_totals(financials: pd.DataFrame) -> pd.DataFrame:
    """Total du bilan par société-année : total actif, sinon total passif."""
    totals = financials[financials["indicator"].isin(TOTAL_TERMS)].copy()
    totals["_priority"] = totals["indicator"].map(
        {code: rank for rank, code in enumerate(TOTAL_TERMS)}
    )
    totals = totals.sort_values("_priority").drop_duplicates(
        ["company_id", "accounting_perimeter", "observation_year"]
    )
    return totals[KEYS + ["value_mad", "indicator"]].rename(
        columns={"value_mad": "total_mad", "indicator": "total_indicator"}
    )


def build_features(
    financials: pd.DataFrame,
    ratio_table: pd.DataFrame,
    companies: pd.DataFrame,
    features: tuple[str, ...] = BALANCE_SHEET_FEATURES,
    exclude_sectors: tuple[str, ...] = (),
) -> Features:
    """Matrice des observations complètes pour ``features``, sans imputation.

    Une variable est soit un code de ratio de niveau (``ratios.DEFINITIONS``),
    soit ``LOG_TOTAL_BALANCE_SHEET`` (logarithme du total du bilan en MAD).
    """
    columns = [_feature_frame(code, financials, ratio_table) for code in features]
    merged = columns[0]
    for frame in columns[1:]:
        merged = merged.merge(frame, on=KEYS, how="inner")
    merged = merged.dropna(subset=list(features))
    merged = merged[~merged["sector"].isin(exclude_sectors)]
    merged = merged.sort_values(["issuer", "observation_year"]).reset_index(drop=True)
    labels = [
        f"{display_name(issuer)} {year}"
        for issuer, year in zip(
            merged["issuer"], merged["observation_year"], strict=True
        )
    ]
    if len(set(labels)) != len(labels):
        # Même société et même année sur deux périmètres : on précise le périmètre.
        labels = [
            f"{label} ({perimeter.lower()})"
            for label, perimeter in zip(
                labels, merged["accounting_perimeter"], strict=True
            )
        ]
    merged.index = pd.Index(labels, name="observation")
    excluded = _excluded(financials, companies, merged, features, exclude_sectors)
    return Features(
        values=merged[list(features)],
        meta=merged[KEYS],
        excluded=excluded,
    )


def run_kmeans(values: pd.DataFrame, max_k: int = MAX_K) -> ClusteringResult:
    """KMeans pour k = 2 .. min(max_k, n − 1), choix du k par la silhouette."""
    n = len(values)
    if n < 3:
        raise ValueError(
            f"{n} observation(s) complète(s) : il en faut au moins 3 pour tester k = 2."
        )
    scaler = StandardScaler()
    scaled = scaler.fit_transform(values.to_numpy(dtype=float))
    runs = {}
    for k in range(2, min(max_k, n - 1) + 1):
        model = KMeans(n_clusters=k, n_init=N_INIT, random_state=RANDOM_STATE)
        labels = model.fit_predict(scaled)
        runs[k] = (model, labels, float(silhouette_score(scaled, labels)))
    scores = pd.DataFrame(
        {"k": list(runs), "silhouette": [run[2] for run in runs.values()]}
    )
    best_score = max(score for _, _, score in runs.values())
    # Égalité (à 1e-9 près) : le plus petit k.
    best_k = min(k for k, run in runs.items() if run[2] >= best_score - 1e-9)
    model, raw_labels, _ = runs[best_k]
    centers = pd.DataFrame(
        scaler.inverse_transform(model.cluster_centers_), columns=values.columns
    )
    # Numérotation stable : groupe 1 = centre le plus haut sur la 1re variable.
    order = centers[values.columns[0]].sort_values(ascending=False).index
    renumber = {old: new for new, old in enumerate(order, start=1)}
    labels = pd.Series(
        [renumber[label] for label in raw_labels], index=values.index, name="groupe"
    )
    centers = centers.loc[order].reset_index(drop=True)
    centers.index = pd.Index(range(1, len(centers) + 1), name="groupe")
    centers = _real_units(centers)
    centers["observations"] = labels.value_counts().sort_index()
    return ClusteringResult(
        scores=scores,
        best_k=best_k,
        best_score=best_score,
        clear_structure=best_score >= CLEAR_STRUCTURE_THRESHOLD,
        labels=labels,
        centers=centers,
        names={group: _name(row) for group, row in centers.iterrows()},
    )


def compare_partitions(first: pd.Series, second: pd.Series) -> dict[str, object]:
    """Ce qui reste groupé ensemble d'une partition à l'autre (observations communes).

    * ``blocks`` : les observations qui partagent le même groupe dans les deux
      partitions ;
    * ``pairs_kept`` / ``pairs_split`` : les paires réunies dans ``first`` qui le
      restent, ou non, dans ``second``.
    """
    common = first.index.intersection(second.index)
    both = pd.DataFrame({"first": first[common], "second": second[common]})
    blocks = [
        sorted(group.index)
        for _, group in both.groupby(["first", "second"])
        if len(group) > 0
    ]
    pairs_kept, pairs_split = [], []
    for a, b in combinations(sorted(common), 2):
        if both.loc[a, "first"] == both.loc[b, "first"]:
            target = (
                pairs_kept
                if both.loc[a, "second"] == both.loc[b, "second"]
                else pairs_split
            )
            target.append((a, b))
    return {
        "common": sorted(common),
        "only_in_first": sorted(first.index.difference(second.index)),
        "blocks": sorted(blocks, key=lambda block: (-len(block), block)),
        "pairs_kept": pairs_kept,
        "pairs_split": pairs_split,
    }


def _feature_frame(
    code: str, financials: pd.DataFrame, ratio_table: pd.DataFrame
) -> pd.DataFrame:
    if code == LOG_TOTAL:
        totals = balance_sheet_totals(financials)
        totals = totals[totals["total_mad"] > 0]
        totals[LOG_TOTAL] = np.log(totals["total_mad"])
        return totals[KEYS + [LOG_TOTAL]]
    definition = DEFINITIONS_BY_CODE.get(code)
    if definition is None or definition.kind != "level":
        raise ValueError(
            f"Variable non admise pour le clustering : {code} "
            "(ratios de niveau ou LOG_TOTAL_BALANCE_SHEET seulement)"
        )
    selected = ratio_table[ratio_table["ratio"] == code]
    return selected[KEYS + ["value_pct"]].rename(columns={"value_pct": code})


def _terms(code: str) -> list[tuple[str, ...]]:
    """Les termes d'une variable : chaque tuple = indicateurs interchangeables."""
    if code == LOG_TOTAL:
        return [TOTAL_TERMS]
    definition = DEFINITIONS_BY_CODE[code]
    return [definition.numerator, definition.denominator]


def _excluded(
    financials: pd.DataFrame,
    companies: pd.DataFrame,
    kept: pd.DataFrame,
    features: tuple[str, ...],
    exclude_sectors: tuple[str, ...],
) -> pd.DataFrame:
    rows = []
    kept_ids = set(kept["company_id"])
    for company in companies.itertuples(index=False):
        if company.company_id in kept_ids:
            continue
        own = financials[financials["company_id"] == company.company_id]
        reason = _exclusion_reason(
            set(own["indicator"]), company.sector, features, exclude_sectors
        )
        rows.append({"Société": company.issuer, "Raison de l'exclusion": reason})
    return pd.DataFrame(rows, columns=["Société", "Raison de l'exclusion"])


def _exclusion_reason(
    available: set[str],
    sector: str,
    features: tuple[str, ...],
    exclude_sectors: tuple[str, ...],
) -> str:
    """Raison lisible : données absentes d'abord, puis secteur exclu."""
    if not available:
        return "aucune donnée vérifiée"
    missing = [
        "pas de " + " ni ".join(INDICATOR_LABELS[o].lower() for o in options)
        for code in features
        for options in _terms(code)
        if not available & set(options)
    ]
    if missing:
        return "; ".join(dict.fromkeys(missing))
    if sector in exclude_sectors:
        return f"secteur exclu de cette variante ({sector})"
    return "variables jamais disponibles la même année et le même périmètre"


def _real_units(centers: pd.DataFrame) -> pd.DataFrame:
    """Centres en unités réelles : % pour les ratios, M MAD pour le total du bilan.

    Le centre du total du bilan est exp(moyenne des log) : une moyenne
    géométrique, en millions de MAD.
    """
    real = pd.DataFrame(index=centers.index)
    for code in centers.columns:
        if code == LOG_TOTAL:
            real["total_bilan_mmad"] = np.exp(centers[code]) / 1_000_000
        else:
            real[f"{code.lower()}_pct"] = centers[code]
    return real


def _name(center: pd.Series) -> str:
    """Nom lisible d'un groupe, déduit de son centre en unités réelles."""
    kind = "Groupe"
    details = []
    if "equity_ratio_pct" in center:
        # Seuils lisibles : plus de la moitié du bilan, un tiers à la moitié, moins.
        ratio = center["equity_ratio_pct"]
        if ratio >= 50:
            kind = "Bilan financé surtout par les capitaux propres"
        elif ratio >= 30:
            kind = "Financement mixte"
        else:
            kind = "Bilan financé surtout par d'autres ressources"
        details.append(f"~{ratio:.0f} % d'autonomie")
    if "total_bilan_mmad" in center:
        details.append(f"bilan ~{_thousands(center['total_bilan_mmad'])} M MAD")
    for column, value in center.items():
        if column.endswith("_pct") and column != "equity_ratio_pct":
            code = column.removesuffix("_pct").upper()
            details.append(f"{FEATURE_LABELS.get(code, code)} ~{value:.1f} %")
    return f"{kind} : {', '.join(details)}"


def _thousands(value: float) -> str:
    return f"{value:,.0f}".replace(",", " ")
