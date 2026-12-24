"""Requêtes de l'application Streamlit sur le snapshot (lecture seule).

Les pages ne font que de la mise en forme : toute la logique de données est
ici, testée sans Streamlit. Règles :

* une donnée absente reste absente (``None`` / ``NaN``) : jamais de zéro ni
  d'estimation ; l'interface affiche « donnée non disponible » ;
* les chiffres affichés viennent des tables du snapshot, jamais du code.
"""

from __future__ import annotations

import math

import duckdb
import pandas as pd

from moroccan_markets_ai.analysis.ratios import NON_INDUSTRIAL_SECTORS

NOT_AVAILABLE = "Donnée non disponible"
NOT_CLASSIFIED = "Non classée (données insuffisantes)"
NO_DATA = "Aucune donnée vérifiée"

GROWTH_CHOICES = {
    "REVENUE_GROWTH": "Chiffre d'affaires",
    "NET_INCOME_GROWTH": "Résultat net",
    "EQUITY_GROWTH": "Capitaux propres",
}
SECTOR_REVENUE = ("BANKING_NET_REVENUE", "INSURANCE_REVENUE", "RENTAL_INCOME")
NET_INCOME_TERMS = ("NET_INCOME", "NET_INCOME_GROUP_SHARE")


# --- Mise en forme française --------------------------------------------------


def _is_missing(value: object) -> bool:
    return (
        value is None
        or (isinstance(value, float) and math.isnan(value))
        or value is pd.NA
    )


def format_number(value: float | None, decimals: int = 2) -> str:
    """1 433,68 (espace fine insécable pour les milliers, virgule décimale)."""
    if _is_missing(value):
        return NOT_AVAILABLE
    text = f"{value:,.{decimals}f}"
    return text.replace(",", "\u202f").replace(".", ",")


def format_mmad(value: float | None) -> str:
    return NOT_AVAILABLE if _is_missing(value) else f"{format_number(value)} M MAD"


def format_pct(value: float | None, decimals: int = 1, signed: bool = False) -> str:
    if _is_missing(value):
        return NOT_AVAILABLE
    text = format_number(abs(value) if signed else value, decimals)
    if signed:
        text = ("+" if value >= 0 else "−") + text
    return f"{text} %"


# --- Vue d'ensemble ----------------------------------------------------------


def pipeline_summary(connection: duckdb.DuckDBPyConnection) -> dict[str, str]:
    return dict(
        connection.execute("SELECT metric, value FROM pipeline_summary").fetchall()
    )


def overview_kpis(connection: duckdb.DuckDBPyConnection) -> dict[str, dict[str, str]]:
    """Les 4 cartes KPI : valeur principale et précision sous la valeur."""
    s = pipeline_summary(connection)
    return {
        "companies": {
            "label": "Sociétés",
            "value": s["companies_with_data"],
            "caption": f"avec chiffres vérifiés, sur {s['companies_in_scope']} du périmètre",
        },
        "reports": {
            "label": "Rapports annuels",
            "value": s["reports_collected"],
            "caption": (
                f"collectés ; {s['reports_with_verified_data']} apportent "
                "au moins un chiffre vérifié"
            ),
        },
        "last_period": {
            "label": "Dernière période",
            "value": s["last_year"],
            "caption": f"exercices couverts : {s['first_year']} à {s['last_year']}",
        },
        "validation_rate": {
            "label": "Taux de validation",
            "value": f"{s['values_validated']} / {s['candidates_extracted']}",
            "caption": (
                f"{s['values_validated']} chiffres validés sur "
                f"{s['candidates_extracted']} candidats extraits"
            ),
        },
    }


def latest_growth(
    connection: duckdb.DuckDBPyConnection, ratio_code: str
) -> pd.DataFrame:
    """Dernière croissance disponible de chaque société pour un indicateur."""
    if ratio_code not in GROWTH_CHOICES:
        raise ValueError(f"Croissance inconnue : {ratio_code}")
    return connection.execute(
        """
        SELECT company_name, sector, accounting_scope, fiscal_year, value_pct,
               numerator_indicator, numerator_source, denominator_source
        FROM ratios
        WHERE ratio_code = ?
        QUALIFY row_number() OVER (PARTITION BY company_id ORDER BY fiscal_year DESC) = 1
        ORDER BY value_pct DESC
        """,
        [ratio_code],
    ).df()


def inflation_series(
    connection: duckdb.DuckDBPyConnection,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Inflation annuelle (Banque mondiale) et glissement annuel mensuel (HCP)."""
    annual = connection.execute(
        "SELECT year, inflation_pct FROM worldbank_annual "
        "WHERE inflation_pct IS NOT NULL ORDER BY year"
    ).df()
    monthly = connection.execute(
        "SELECT month, yoy_pct FROM hcp_cpi_monthly "
        "WHERE category = 'Indice Général' AND yoy_pct IS NOT NULL ORDER BY month"
    ).df()
    monthly["month"] = pd.to_datetime(monthly["month"])
    return annual, monthly


def companies_table(connection: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Tableau des sociétés : secteur, couverture et groupe k-means."""
    frame = connection.execute(
        """
        SELECT c.company_name, c.sector, c.has_verified_data, c.cluster_name,
               count(v.indicator) AS values_count,
               min(v.fiscal_year) AS first_year, max(v.fiscal_year) AS last_year
        FROM companies AS c
        LEFT JOIN financial_values AS v USING (company_id)
        GROUP BY ALL
        ORDER BY values_count DESC, c.company_name
        """
    ).df()
    short, detail = zip(
        *(split_cluster_name(name) for name in frame["cluster_name"]), strict=True
    )
    group = pd.Series(short, index=frame.index).where(
        frame["cluster_name"].notna(), NOT_CLASSIFIED
    )
    group = group.where(frame["has_verified_data"], NO_DATA)
    years = [
        "—"
        if _is_missing(first)
        else (f"{first}" if first == last else f"{first}–{last}")
        for first, last in zip(frame["first_year"], frame["last_year"], strict=True)
    ]
    return pd.DataFrame(
        {
            "Société": frame["company_name"],
            "Secteur": frame["sector"],
            "Valeurs vérifiées": frame["values_count"].astype(int),
            "Exercices": years,
            "Groupe (structure du bilan)": group,
            "Détail du groupe": pd.Series(detail, index=frame.index).fillna(""),
        }
    )


def split_cluster_name(name: object) -> tuple[str | None, str | None]:
    """« Financement mixte : ~37 % d'autonomie, … » → (nom court, détail)."""
    if _is_missing(name) or not isinstance(name, str):
        return None, None
    short, _, detail = name.partition(" : ")
    return short, detail or None


def rounded_to_million(
    connection: duckdb.DuckDBPyConnection, ratio_code: str
) -> list[str]:
    """Sociétés dont tous les montants de cette croissance sont publiés en millions entiers.

    Leur variation en % est alors un ordre de grandeur, pas une mesure précise.
    """
    rows = connection.execute(
        """
        SELECT company_name
        FROM ratios
        WHERE ratio_code = ?
        GROUP BY company_name
        HAVING bool_and(numerator_mad % 1000000 = 0 AND denominator_mad % 1000000 = 0)
        ORDER BY company_name
        """,
        [ratio_code],
    ).fetchall()
    return [name for (name,) in rows]


# --- Page Société ------------------------------------------------------------


def company_options(connection: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Les sociétés à proposer : celles qui ont des données d'abord."""
    return connection.execute(
        "SELECT company_id, company_name, sector, has_verified_data, cluster_name "
        "FROM companies ORDER BY has_verified_data DESC, company_name"
    ).df()


def company_values(
    connection: duckdb.DuckDBPyConnection, company_id: str
) -> pd.DataFrame:
    return connection.execute(
        "SELECT * FROM financial_values WHERE company_id = ? "
        "ORDER BY fiscal_year, indicator",
        [company_id],
    ).df()


def company_ratios(
    connection: duckdb.DuckDBPyConnection, company_id: str
) -> pd.DataFrame:
    return connection.execute(
        "SELECT * FROM ratios WHERE company_id = ? ORDER BY ratio_code, fiscal_year",
        [company_id],
    ).df()


def revenue_series(
    values: pd.DataFrame, sector: str
) -> tuple[pd.DataFrame, str | None]:
    """Chiffre d'affaires par année (ou revenus du secteur pour banques/assurances/foncières).

    Un seul indicateur pour toute la série, celui qui couvre le plus d'années
    parmi ceux admis, dans l'ordre de préférence du secteur.
    """
    preferred = (
        (*SECTOR_REVENUE, "REVENUE")
        if sector in NON_INDUSTRIAL_SECTORS
        else ("REVENUE",)
    )
    return _single_indicator_series(values, preferred)


def net_income_series(values: pd.DataFrame) -> tuple[pd.DataFrame, str | None]:
    """Résultat net total par année ; sinon résultat net part du groupe."""
    return _single_indicator_series(values, NET_INCOME_TERMS)


def _single_indicator_series(
    values: pd.DataFrame, preferred: tuple[str, ...]
) -> tuple[pd.DataFrame, str | None]:
    candidates = values[values["indicator"].isin(preferred)]
    if candidates.empty:
        return pd.DataFrame(columns=["fiscal_year", "value_mmad"]), None
    counts = candidates.groupby("indicator")["fiscal_year"].nunique()
    best = max(
        preferred, key=lambda code: (counts.get(code, 0), -preferred.index(code))
    )
    series = candidates[candidates["indicator"] == best].sort_values("fiscal_year")
    # Un seul périmètre : le consolidé s'il existe.
    scopes = set(series["accounting_scope"])
    scope = "CONSOLIDATED" if "CONSOLIDATED" in scopes else min(scopes)
    series = series[series["accounting_scope"] == scope]
    return series[
        ["fiscal_year", "value_mmad", "indicator_label", "pdf_file", "page"]
    ], best


def margin_series(
    ratios_frame: pd.DataFrame, sector: str
) -> tuple[pd.DataFrame, str | None]:
    """Marge nette par année ; pour les secteurs financiers, le ratio sectoriel."""
    code = (
        "NET_INCOME_TO_SECTOR_REVENUE"
        if sector in NON_INDUSTRIAL_SECTORS
        else "NET_MARGIN"
    )
    series = ratios_frame[ratios_frame["ratio_code"] == code]
    if series.empty:
        return series, None
    return series.sort_values("fiscal_year"), code


def latest_cards(
    values: pd.DataFrame, ratios_frame: pd.DataFrame, sector: str
) -> list[dict[str, str]]:
    """Cartes KPI : la dernière valeur disponible de chaque indicateur.

    L'année va dans le titre (« Chiffre d'affaires (2023) ») et la valeur reste
    courte (« 4 995,8 M MAD ») pour ne jamais être coupée. « Donnée non
    disponible » seulement si l'indicateur n'existe pour aucune année.
    """
    revenue, revenue_code = revenue_series(values, sector)
    net_income, net_code = net_income_series(values)
    equity, _ = _single_indicator_series(values, ("EQUITY",))
    margin, _ = margin_series(ratios_frame, sector)
    financial = sector in NON_INDUSTRIAL_SECTORS

    revenue_label = (
        revenue["indicator_label"].iloc[0]
        if revenue_code
        else ("Revenus du secteur" if financial else "Chiffre d'affaires")
    )
    net_label = (
        "RN part du groupe" if net_code == "NET_INCOME_GROUP_SHARE" else "Résultat net"
    )
    margin_label = "RN / revenus du secteur" if financial else "Marge nette"

    def card(label: str, frame: pd.DataFrame, column: str, unit: str) -> dict[str, str]:
        if frame.empty:
            return {"label": label, "value": NOT_AVAILABLE}
        row = frame.sort_values("fiscal_year").iloc[-1]
        number = format_number(float(row[column]), decimals=1)
        return {
            "label": f"{label} ({int(row['fiscal_year'])})",
            "value": f"{number} {unit}",
        }

    return [
        card(revenue_label, revenue, "value_mmad", "M MAD"),
        card(net_label, net_income, "value_mmad", "M MAD"),
        card("Capitaux propres", equity, "value_mmad", "M MAD"),
        card(margin_label, margin, "value_pct", "%"),
    ]


def sources_table(values: pd.DataFrame) -> pd.DataFrame:
    """« D'où viennent les chiffres » : chaque valeur avec son PDF et sa page."""
    return pd.DataFrame(
        {
            "Exercice": values["fiscal_year"].astype(int),
            "Indicateur": values["indicator_label"],
            "Périmètre": values["accounting_scope"].map(
                {"CONSOLIDATED": "Consolidé", "SOCIAL": "Social"}
            ),
            "Valeur": values["value_mmad"].map(format_number),
            "Unité": "M MAD",
            "Source": [
                f"{pdf}, p. {page}"
                for pdf, page in zip(values["pdf_file"], values["page"], strict=True)
            ],
            "Valeur comparative (N-1)": values["is_comparative"].map(
                {True: "oui", False: "non"}
            ),
        }
    ).reset_index(drop=True)
