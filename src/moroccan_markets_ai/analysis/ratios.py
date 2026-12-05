"""Ratios financiers documentés (phase 3), calculés sans imputation.

Règles communes à tous les ratios :

* numérateur et dénominateur viennent de la **même société, même année et même
  périmètre** (consolidé ou social), en MAD ; sinon le ratio n'existe pas ;
* quand plusieurs indicateurs peuvent servir de terme, ils sont essayés dans un
  ordre fixe et la colonne ``numerator_indicator`` / ``denominator_indicator``
  dit lequel est utilisé (par exemple le résultat net total, sinon la part du
  groupe) ;
* les croissances comparent deux années **consécutives** du même indicateur et
  passent par ``calculate_growth`` de l'entrepôt ;
* chaque ligne garde la provenance de ses deux termes (PDF AMMC et page).

Les banques, assurances et foncières n'ont pas de chiffre d'affaires
industriel : la marge nette et la marge d'exploitation ne leur sont pas
appliquées. Leur résultat est rapporté à leurs propres revenus (produit net
bancaire, revenus d'assurance, revenus locatifs) dans un ratio distinct, non
comparable aux marges des industriels.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from moroccan_markets_ai.analysis.dataset import INDICATOR_LABELS, PERIMETER_LABELS
from moroccan_markets_ai.data.warehouse.financial_analytics import calculate_growth

NON_INDUSTRIAL_SECTORS = frozenset({"Banques", "Assurances", "Immobilier"})
NET_INCOME_TERMS = ("NET_INCOME", "NET_INCOME_GROUP_SHARE")
GROUP_COLUMNS = ["company_id", "accounting_perimeter"]


@dataclass(frozen=True)
class RatioDefinition:
    code: str
    label: str
    formula: str
    numerator: tuple[str, ...]  # indicateurs essayés dans cet ordre
    denominator: tuple[str, ...]
    sectors: str  # "industrial", "non_industrial" ou "all"
    limits: str
    kind: str = "level"  # "level" (ratio d'une année) ou "growth"


DEFINITIONS: tuple[RatioDefinition, ...] = (
    RatioDefinition(
        code="NET_MARGIN",
        label="Marge nette",
        formula="Résultat net / chiffre d'affaires",
        numerator=NET_INCOME_TERMS,
        denominator=("REVENUE",),
        sectors="industrial",
        limits=(
            "Numérateur : résultat net total s'il existe, sinon résultat net part du "
            "groupe (colonne numerator_indicator). La part du groupe exclut les "
            "minoritaires alors que le chiffre d'affaires consolidé les inclut : la "
            "marge est alors légèrement différente. Hors banques, assurances et "
            "foncières."
        ),
    ),
    RatioDefinition(
        code="OPERATING_MARGIN",
        label="Marge d'exploitation",
        formula="Résultat d'exploitation / chiffre d'affaires",
        numerator=("OPERATING_INCOME",),
        denominator=("REVENUE",),
        sectors="industrial",
        limits="Hors banques, assurances et foncières.",
    ),
    RatioDefinition(
        code="ROE",
        label="Rentabilité des capitaux propres (ROE)",
        formula="Résultat net / capitaux propres de fin d'année",
        numerator=NET_INCOME_TERMS,
        denominator=("EQUITY",),
        sectors="all",
        limits=(
            "Numérateur : résultat net total s'il existe, sinon part du groupe "
            "(colonne numerator_indicator) ; les capitaux propres publiés ne précisent "
            "pas toujours s'ils incluent les minoritaires, le rapport peut donc mêler "
            "deux périmètres de propriété. Dénominateur : capitaux propres de fin "
            "d'année (même année), pas une moyenne début/fin d'exercice ; une forte "
            "variation des capitaux propres dans l'année fausse le ratio."
        ),
    ),
    RatioDefinition(
        code="EQUITY_RATIO",
        label="Autonomie financière",
        formula="Capitaux propres / total du bilan",
        numerator=("EQUITY",),
        denominator=("TOTAL_ASSETS", "TOTAL_LIABILITIES_AND_EQUITY"),
        sectors="all",
        limits=(
            "Total du bilan = total actif s'il existe, sinon total passif (égaux par "
            "construction du bilan). Pour une banque ou un assureur, un niveau faible "
            "est normal (activité financée par les dépôts ou les provisions "
            "techniques)."
        ),
    ),
    RatioDefinition(
        code="NET_INCOME_TO_SECTOR_REVENUE",
        label="Résultat net / revenus du secteur",
        formula=(
            "Résultat net / produit net bancaire, revenus d'assurance ou revenus "
            "locatifs"
        ),
        numerator=NET_INCOME_TERMS,
        denominator=("BANKING_NET_REVENUE", "INSURANCE_REVENUE", "RENTAL_INCOME"),
        sectors="non_industrial",
        limits=(
            "Banques, assurances et foncières seulement. Non comparable à la marge "
            "nette des industriels : le dénominateur n'est pas un chiffre d'affaires."
        ),
    ),
    RatioDefinition(
        code="REVENUE_GROWTH",
        label="Croissance du chiffre d'affaires",
        formula="(CA de l'année N − CA N−1) / |CA N−1|",
        numerator=("REVENUE",),
        denominator=("REVENUE",),
        sectors="all",
        limits="Années consécutives uniquement ; calculée par calculate_growth.",
        kind="growth",
    ),
    RatioDefinition(
        code="NET_INCOME_GROWTH",
        label="Croissance du résultat net",
        formula="(RN de l'année N − RN N−1) / |RN N−1|",
        numerator=NET_INCOME_TERMS,
        denominator=NET_INCOME_TERMS,
        sectors="all",
        limits=(
            "Résultat net total si les deux années l'ont, sinon part du groupe si les "
            "deux années l'ont : jamais l'un contre l'autre. Sur une base proche de "
            "zéro, le pourcentage est trompeur."
        ),
        kind="growth",
    ),
    RatioDefinition(
        code="EQUITY_GROWTH",
        label="Croissance des capitaux propres",
        formula="(CP de l'année N − CP N−1) / |CP N−1|",
        numerator=("EQUITY",),
        denominator=("EQUITY",),
        sectors="all",
        limits="Années consécutives uniquement ; calculée par calculate_growth.",
        kind="growth",
    ),
)

DEFINITIONS_BY_CODE = {definition.code: definition for definition in DEFINITIONS}

RATIO_COLUMNS = [
    "company_id",
    "issuer",
    "sector",
    "accounting_perimeter",
    "observation_year",
    "ratio",
    "ratio_label",
    "value_pct",
    "numerator_indicator",
    "numerator_mad",
    "numerator_source",
    "denominator_indicator",
    "denominator_mad",
    "denominator_source",
]


def definitions_table() -> pd.DataFrame:
    """Le tableau des définitions affiché dans le notebook (en français)."""

    def terms(codes: tuple[str, ...]) -> str:
        return " sinon ".join(INDICATOR_LABELS[code] for code in codes)

    sectors = {
        "industrial": "Hors banques, assurances, foncières",
        "non_industrial": "Banques, assurances, foncières",
        "all": "Toutes",
    }
    return pd.DataFrame(
        [
            {
                "Code": d.code,
                "Ratio": d.label,
                "Formule": d.formula,
                "Numérateur (ordre d'essai)": terms(d.numerator),
                "Dénominateur (ordre d'essai)": terms(d.denominator),
                "Périmètre": "Même société, même année, même périmètre"
                if d.kind == "level"
                else "Même société, même périmètre, années N−1 et N",
                "Sociétés": sectors[d.sectors],
                "Limites": d.limits,
            }
            for d in DEFINITIONS
        ]
    )


def compute_ratios(financials: pd.DataFrame, pdf_names: dict[str, str]) -> pd.DataFrame:
    """Table longue « société × année × ratio », avec la provenance des termes."""
    rows: list[dict[str, object]] = []
    for (_company, _perimeter), group in financials.groupby(GROUP_COLUMNS):
        sector = str(group["sector"].iloc[0])
        industrial = sector not in NON_INDUSTRIAL_SECTORS
        by_key = {
            (int(row.observation_year), row.indicator): row
            for row in group.itertuples(index=False)
        }
        years = sorted({year for year, _ in by_key})
        for definition in DEFINITIONS:
            if not _applies(definition, industrial):
                continue
            if definition.kind == "level":
                rows += _level_rows(definition, by_key, years, pdf_names)
            else:
                rows += _growth_rows(definition, by_key, years, pdf_names)
    table = pd.DataFrame(rows, columns=RATIO_COLUMNS)
    order = {d.code: position for position, d in enumerate(DEFINITIONS)}
    table["_order"] = table["ratio"].map(order)
    return (
        table.sort_values(["issuer", "_order", "observation_year"])
        .drop(columns="_order")
        .reset_index(drop=True)
    )


def ratio_matrix(ratios: pd.DataFrame, kind: str = "level") -> pd.DataFrame:
    """Vue large : société et année en ligne, ratio en colonne (valeurs en %)."""
    codes = [d.code for d in DEFINITIONS if d.kind == kind]
    selected = ratios[ratios["ratio"].isin(codes)].copy()
    selected["perimetre"] = selected["accounting_perimeter"].map(PERIMETER_LABELS)
    matrix = selected.pivot_table(
        index=["issuer", "perimetre", "observation_year"],
        columns="ratio",
        values="value_pct",
        aggfunc="first",
    )
    matrix = matrix.reindex(columns=[c for c in codes if c in matrix.columns])
    matrix.columns = [DEFINITIONS_BY_CODE[c].label for c in matrix.columns]
    matrix.index.names = ["Société", "Périmètre", "Année"]
    return matrix


def _applies(definition: RatioDefinition, industrial: bool) -> bool:
    if definition.sectors == "industrial":
        return industrial
    if definition.sectors == "non_industrial":
        return not industrial
    return True


def _first_available(by_key: dict, year: int, codes: tuple[str, ...]):
    for code in codes:
        row = by_key.get((year, code))
        if row is not None:
            return row
    return None


def _level_rows(
    definition: RatioDefinition,
    by_key: dict,
    years: list[int],
    pdf_names: dict[str, str],
) -> list[dict[str, object]]:
    rows = []
    for year in years:
        numerator = _first_available(by_key, year, definition.numerator)
        denominator = _first_available(by_key, year, definition.denominator)
        if numerator is None or denominator is None or denominator.value_mad == 0:
            continue
        value = numerator.value_mad / denominator.value_mad * 100
        rows.append(_row(definition, year, value, numerator, denominator, pdf_names))
    return rows


def _growth_rows(
    definition: RatioDefinition,
    by_key: dict,
    years: list[int],
    pdf_names: dict[str, str],
) -> list[dict[str, object]]:
    rows = []
    for year in years:
        for code in definition.numerator:
            current = by_key.get((year, code))
            previous = by_key.get((year - 1, code))
            if current is None or previous is None:
                continue
            result = calculate_growth(_observation(previous), _observation(current))
            if result["growth_pct"] is not None:
                value = float(result["growth_pct"])
                rows.append(_row(definition, year, value, current, previous, pdf_names))
            break  # le même indicateur sur les deux années : on n'essaie pas le suivant
    return rows


def _observation(row) -> dict[str, object]:
    return {
        "company_id": row.company_id,
        "indicator": row.indicator,
        "accounting_perimeter": row.accounting_perimeter,
        "currency": row.currency,
        # load_financials a déjà vérifié que la valeur est sélectionnée sans conflit.
        "selection_status": "AVAILABLE",
        "normalized_value": row.value_mad,
    }


def _source(row, pdf_names: dict[str, str]) -> str:
    pdf = pdf_names.get(row.source_pdf_sha256)
    if pdf is None:
        raise ValueError(f"PDF source inconnu pour l'empreinte {row.source_pdf_sha256}")
    return f"{pdf} p. {row.page_number}"


def _row(
    definition: RatioDefinition,
    year: int,
    value: float,
    numerator,
    denominator,
    pdf_names: dict[str, str],
) -> dict[str, object]:
    return {
        "company_id": numerator.company_id,
        "issuer": numerator.issuer,
        "sector": numerator.sector,
        "accounting_perimeter": numerator.accounting_perimeter,
        "observation_year": year,
        "ratio": definition.code,
        "ratio_label": definition.label,
        "value_pct": value,
        "numerator_indicator": numerator.indicator,
        "numerator_mad": numerator.value_mad,
        "numerator_source": _source(numerator, pdf_names),
        "denominator_indicator": denominator.indicator,
        "denominator_mad": denominator.value_mad,
        "denominator_source": _source(denominator, pdf_names),
    }
