"""Les trois constats financiers de la phase 3, calculés sans imputation.

Chaque constat part des valeurs uniques chargées par ``dataset.load_financials``
(une valeur par société, année, indicateur et périmètre) et ne compare que des
valeurs de la **même société et du même périmètre**, en MAD. Les croissances
réutilisent ``calculate_growth`` de l'entrepôt, qui refuse toute comparaison
entre sociétés, indicateurs, périmètres ou devises différents.

Choix documentés :

* **marge nette = résultat net total / chiffre d'affaires** : le chiffre
  d'affaires consolidé couvre tout le groupe, minoritaires compris ; le
  numérateur cohérent est donc le résultat net total (``NET_INCOME``), pas la
  part du groupe (``NET_INCOME_GROUP_SHARE``), qui est citée à part ;
* **autonomie financière = capitaux propres / total du bilan**, le total du
  bilan étant ``TOTAL_LIABILITIES_AND_EQUITY`` (égal au total de l'actif par
  construction du bilan).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

import pandas as pd

from moroccan_markets_ai.analysis.dataset import INDICATOR_LABELS
from moroccan_markets_ai.data.warehouse.financial_analytics import calculate_growth
from moroccan_markets_ai.data.warehouse.loader import PROJECT_ROOT

PDF_SOURCES_FILE = PROJECT_ROOT / "config" / "quality" / "ammc" / "fqg_pdf_sources.json"

S2M = "s2m"
LESIEUR_CRISTAL = "lesieur_cristal"
SOTHEMA = "sothema"

CONSOLIDATED = "CONSOLIDATED"
MILLION = 1_000_000


@dataclass(frozen=True)
class Finding:
    """Un constat : ses valeurs, ses indicateurs calculés et leurs sources."""

    company_id: str
    issuer: str
    table: pd.DataFrame  # une ligne par année, une colonne par indicateur (MAD)
    metrics: dict[str, object] = field(default_factory=dict)
    sources: pd.DataFrame = field(default_factory=pd.DataFrame)

    def source_lines(self) -> list[str]:
        """« PDF p. X (indicateurs ; années) », une ligne par PDF et page.

        Les lignes suivent l'ordre chronologique des années citées.
        """
        lines = []
        groups = self.sources.groupby(["pdf_file", "page_number"], sort=False)
        ordered = sorted(
            groups,
            key=lambda item: (
                item[1]["observation_year"].min(),
                item[1]["observation_year"].max(),
            ),
        )
        for (pdf, page), group in ordered:
            labels = ", ".join(
                dict.fromkeys(INDICATOR_LABELS.get(i, i) for i in group["indicator"])
            )
            years = ", ".join(str(y) for y in sorted(set(group["observation_year"])))
            lines.append(f"{pdf} p. {page} ({labels} ; {years})")
        return lines


def load_pdf_names(path: Path = PDF_SOURCES_FILE) -> dict[str, str]:
    """Empreinte SHA-256 du PDF → nom du fichier AMMC (pour citer les sources)."""
    reports = json.loads(Path(path).read_text(encoding="utf-8"))["reports"]
    return {report["pdf_sha256"]: report["pdf_file"] for report in reports}


def company_values(
    financials: pd.DataFrame,
    company_id: str,
    indicators: list[str],
    perimeter: str = CONSOLIDATED,
) -> pd.DataFrame:
    """Les valeurs d'une société et d'un périmètre, pour les indicateurs donnés."""
    selected = financials[
        (financials["company_id"] == company_id)
        & (financials["accounting_perimeter"] == perimeter)
        & (financials["indicator"].isin(indicators))
    ]
    if selected.empty:
        raise ValueError(
            f"Aucune valeur pour {company_id} ({perimeter}) : {', '.join(indicators)}"
        )
    return selected


def wide_table(values: pd.DataFrame, indicators: list[str]) -> pd.DataFrame:
    """Année en ligne, indicateur en colonne ; une case vide reste vide (NaN)."""
    table = values.pivot(
        index="observation_year", columns="indicator", values="value_mad"
    )
    table = table.reindex(columns=[i for i in indicators if i in table.columns])
    table.index.name = "observation_year"
    table.columns.name = None
    return table.sort_index()


def growth_pct(
    values: pd.DataFrame, indicator: str, first_year: int, second_year: int
) -> float | None:
    """Croissance en % via ``calculate_growth`` ; ``None`` si non comparable."""
    result = calculate_growth(
        _as_observation(values, indicator, first_year),
        _as_observation(values, indicator, second_year),
    )
    return None if result["growth_pct"] is None else float(result["growth_pct"])


def ratio_pct(
    table: pd.DataFrame, numerator: str, denominator: str
) -> dict[int, float]:
    """Ratio en %, seulement pour les années où les deux termes existent."""
    if numerator not in table or denominator not in table:
        return {}
    both = table[[numerator, denominator]].dropna()
    both = both[both[denominator] != 0]
    return {
        int(year): float(row[numerator] / row[denominator] * 100)
        for year, row in both.iterrows()
    }


def growth_and_margin(
    financials: pd.DataFrame,
    pdf_names: dict[str, str],
    company_id: str = S2M,
    first_year: int = 2024,
    last_year: int = 2025,
) -> Finding:
    """Constat 1 : croissance de l'activité et du résultat, marges (S2M)."""
    indicators = ["REVENUE", "OPERATING_INCOME", "NET_INCOME", "NET_INCOME_GROUP_SHARE"]
    values = company_values(financials, company_id, indicators)
    table = wide_table(values, indicators)
    group_share_above_total = []
    if {"NET_INCOME", "NET_INCOME_GROUP_SHARE"} <= set(table.columns):
        both = table[["NET_INCOME", "NET_INCOME_GROUP_SHARE"]].dropna()
        group_share_above_total = [
            int(year)
            for year, row in both.iterrows()
            if row["NET_INCOME_GROUP_SHARE"] > row["NET_INCOME"]
        ]
    metrics: dict[str, object] = {
        "first_year": first_year,
        "last_year": last_year,
        "revenue_growth_pct": growth_pct(values, "REVENUE", first_year, last_year),
        "net_income_growth_pct": growth_pct(
            values, "NET_INCOME", first_year, last_year
        ),
        "net_income_group_share_growth_pct": growth_pct(
            values, "NET_INCOME_GROUP_SHARE", first_year, last_year
        ),
        "net_margin_pct": ratio_pct(table, "NET_INCOME", "REVENUE"),
        "operating_margin_pct": ratio_pct(table, "OPERATING_INCOME", "REVENUE"),
        # Années où la part du groupe dépasse le résultat total : la part des
        # minoritaires est alors négative.
        "group_share_above_total_years": group_share_above_total,
    }
    return _finding(company_id, values, table, metrics, pdf_names)


def profit_trajectory(
    financials: pd.DataFrame,
    pdf_names: dict[str, str],
    worldbank: pd.DataFrame | None = None,
    company_id: str = LESIEUR_CRISTAL,
    indicator: str = "NET_INCOME_GROUP_SHARE",
) -> Finding:
    """Constat 2 : trajectoire d'un résultat sur toute la série (Lesieur Cristal).

    L'inflation de la Banque mondiale est jointe comme **contexte** pour les
    mêmes années ; aucun lien de cause à effet n'est calculé.
    """
    values = company_values(financials, company_id, [indicator])
    table = wide_table(values, [indicator])
    years = [int(year) for year in table.index]
    first_year, last_year = years[0], years[-1]
    yearly = {
        int(second): growth_pct(values, indicator, int(first), int(second))
        for first, second in pairwise(years)
    }
    metrics: dict[str, object] = {
        "indicator": indicator,
        "first_year": first_year,
        "last_year": last_year,
        "change_over_period_pct": growth_pct(values, indicator, first_year, last_year),
        "yearly_change_pct": yearly,
        # Valeurs publiées en millions entiers : les variations sont des ordres
        # de grandeur, pas des mesures précises.
        "rounded_to_million": bool((table[indicator] % MILLION == 0).all()),
    }
    if worldbank is not None:
        inflation = worldbank.get("inflation_consumer_prices_annual_pct")
        if inflation is not None:
            metrics["inflation_pct"] = {
                year: float(inflation[year])
                for year in years
                if year in inflation.index and pd.notna(inflation[year])
            }
    return _finding(company_id, values, table, metrics, pdf_names)


def balance_sheet_strength(
    financials: pd.DataFrame,
    pdf_names: dict[str, str],
    company_id: str = SOTHEMA,
) -> Finding:
    """Constat 3 : capitaux propres, total du bilan et autonomie financière (Sothema)."""
    indicators = ["EQUITY", "TOTAL_LIABILITIES_AND_EQUITY"]
    values = company_values(financials, company_id, indicators)
    table = wide_table(values, indicators)
    years = [int(year) for year in table.index]
    first_year, last_year = years[0], years[-1]
    previous_year = years[-2] if len(years) > 1 else last_year
    autonomy = ratio_pct(table, "EQUITY", "TOTAL_LIABILITIES_AND_EQUITY")
    metrics: dict[str, object] = {
        "first_year": first_year,
        "last_year": last_year,
        "equity_growth_over_period_pct": growth_pct(
            values, "EQUITY", first_year, last_year
        ),
        "equity_growth_last_year_pct": growth_pct(
            values, "EQUITY", previous_year, last_year
        ),
        "balance_sheet_growth_last_year_pct": growth_pct(
            values, "TOTAL_LIABILITIES_AND_EQUITY", previous_year, last_year
        ),
        "equity_ratio_pct": autonomy,
        "equity_ratio_range_pts": (
            max(autonomy.values()) - min(autonomy.values()) if autonomy else None
        ),
    }
    return _finding(company_id, values, table, metrics, pdf_names)


def _as_observation(
    values: pd.DataFrame, indicator: str, year: int
) -> dict[str, object] | None:
    """Ligne au format attendu par ``calculate_growth`` (ou ``None`` si absente)."""
    match = values[
        (values["indicator"] == indicator) & (values["observation_year"] == year)
    ]
    if match.empty:
        return None
    row = match.iloc[0]
    return {
        "company_id": row["company_id"],
        "indicator": row["indicator"],
        "accounting_perimeter": row["accounting_perimeter"],
        "currency": row["currency"],
        # load_financials a déjà vérifié que la valeur est sélectionnée sans conflit.
        "selection_status": "AVAILABLE",
        "normalized_value": row["value_mad"],
    }


def _finding(
    company_id: str,
    values: pd.DataFrame,
    table: pd.DataFrame,
    metrics: dict[str, object],
    pdf_names: dict[str, str],
) -> Finding:
    sources = values[
        ["observation_year", "indicator", "page_number", "source_pdf_sha256"]
    ].copy()
    sources["pdf_file"] = sources["source_pdf_sha256"].map(pdf_names)
    missing = sources.loc[sources["pdf_file"].isna(), "source_pdf_sha256"]
    if not missing.empty:
        raise ValueError(
            "PDF source inconnu pour les empreintes : "
            + ", ".join(sorted(set(missing)))
        )
    return Finding(
        company_id=company_id,
        issuer=str(values["issuer"].iloc[0]),
        table=table,
        metrics=metrics,
        sources=sources.sort_values(["observation_year", "indicator"]).reset_index(
            drop=True
        ),
    )
