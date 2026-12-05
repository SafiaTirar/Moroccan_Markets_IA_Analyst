"""Chargement en lecture seule du jeu de données analytique (phase 3).

Règles appliquées ici, pour toute la suite de l'analyse :

* la base est ouverte en lecture seule : l'analyse ne modifie jamais l'entrepôt ;
* une seule valeur par (société, année, indicateur, périmètre), choisie par la
  politique ``LATEST_AVAILABLE`` de l'entrepôt : la valeur du rapport le plus
  récent qui publie cette année ;
* chaque valeur garde sa provenance (empreinte du PDF, page, tableau,
  identifiant de vérification) ;
* aucune valeur n'est imputée, arrondie ou recalculée à ce stade.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

from moroccan_markets_ai.data.warehouse.loader import PROJECT_ROOT

FQG_DATABASE = PROJECT_ROOT / "data" / "warehouse" / "moroccan_markets_fqg.duckdb"
SELECTION_VIEW = "v_financial_latest_available"

INDICATOR_LABELS: dict[str, str] = {
    "REVENUE": "Chiffre d'affaires",
    "BANKING_NET_REVENUE": "Produit net bancaire",
    "INSURANCE_REVENUE": "Revenus d'assurance",
    "RENTAL_INCOME": "Revenus locatifs",
    "OPERATING_INCOME": "Résultat d'exploitation",
    "NET_INCOME": "Résultat net",
    "NET_INCOME_GROUP_SHARE": "Résultat net part du groupe",
    "EQUITY": "Capitaux propres",
    "TOTAL_ASSETS": "Total actif",
    "TOTAL_LIABILITIES_AND_EQUITY": "Total passif",
    "SHARE_CAPITAL": "Capital social",
    "CUSTOMER_LOANS": "Crédits à la clientèle",
}

PERIMETER_LABELS: dict[str, str] = {
    "CONSOLIDATED": "Consolidé",
    "SOCIAL": "Social",
}

KEY_COLUMNS = ["company_id", "observation_year", "indicator", "accounting_perimeter"]

_FINANCIAL_QUERY = f"""
SELECT
    company_id,
    issuer,
    sector,
    CAST(observation_year AS INTEGER) AS observation_year,
    indicator,
    accounting_perimeter,
    currency,
    CAST(normalized_value AS DOUBLE) AS value_mad,
    is_comparative,
    CAST(selected_report_exercise_year AS INTEGER) AS report_exercise_year,
    CAST(available_version_count AS INTEGER) AS available_version_count,
    page_number,
    table_id,
    source_pdf_sha256,
    verification_reference_id,
    verification_status,
    selection_status
FROM {SELECTION_VIEW}
ORDER BY company_id, indicator, accounting_perimeter, observation_year
"""


class AnalysisDataError(ValueError):
    """Les données de l'entrepôt ne respectent pas une règle de l'analyse."""


def connect(database: Path | str | None = None) -> duckdb.DuckDBPyConnection:
    """Ouvre l'entrepôt en lecture seule.

    Lève ``FileNotFoundError`` avec la commande à lancer si la base est absente.
    """
    path = Path(database) if database is not None else FQG_DATABASE
    if not path.is_file():
        raise FileNotFoundError(
            f"Base DuckDB introuvable : {path}. "
            "Construisez-la avec `uv run fqg-warehouse` (voir README)."
        )
    return duckdb.connect(str(path), read_only=True)


def load_companies(connection: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Les sociétés du périmètre du projet, y compris celles sans donnée."""
    return connection.execute(
        "SELECT company_id, issuer, sector FROM dim_company ORDER BY issuer"
    ).df()


def load_financials(connection: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Une ligne par (société, année, indicateur, périmètre), avec sa provenance.

    Vérifie que chaque valeur est sélectionnée sans conflit, VERIFIED, en MAD,
    non nulle et unique par clé ; sinon lève ``AnalysisDataError``.
    """
    frame = connection.execute(_FINANCIAL_QUERY).df()
    _check_financials(frame)
    return frame.drop(columns=["selection_status"]).reset_index(drop=True)


def _check_financials(frame: pd.DataFrame) -> None:
    errors: list[str] = []
    conflicts = frame[frame["selection_status"] != "AVAILABLE"]
    if not conflicts.empty:
        keys = conflicts[KEY_COLUMNS].astype(str).agg("/".join, axis=1)
        errors.append("Versions en conflit : " + ", ".join(sorted(keys)))
    if frame["value_mad"].isna().any():
        errors.append("Valeurs manquantes dans la sélection")
    if (frame["verification_status"] != "VERIFIED").any():
        errors.append("Valeurs non VERIFIED dans la sélection")
    if (frame["currency"] != "MAD").any():
        errors.append("Devise autre que MAD dans la sélection")
    if frame.duplicated(KEY_COLUMNS).any():
        errors.append("Plusieurs valeurs pour une même clé")
    if errors:
        raise AnalysisDataError("; ".join(errors))


def database_summary(connection: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Comptages de référence de l'entrepôt, pour situer le jeu analytique."""
    queries = {
        "companies_in_scope": "SELECT count(*) FROM dim_company",
        "verified_observations": "SELECT count(*) FROM fact_financial_observations",
        "current_observations": (
            "SELECT count(*) FROM fact_financial_observations WHERE NOT is_comparative"
        ),
        "comparative_observations": (
            "SELECT count(*) FROM fact_financial_observations WHERE is_comparative"
        ),
        "selected_values": f"SELECT count(*) FROM {SELECTION_VIEW}",
        "companies_with_data": (
            "SELECT count(DISTINCT company_id) FROM fact_financial_observations"
        ),
        "hcp_rows": "SELECT count(*) FROM fact_hcp_monthly",
        "worldbank_rows": "SELECT count(*) FROM fact_worldbank_annual",
    }
    return {
        name: int(connection.execute(sql).fetchone()[0])
        for name, sql in queries.items()
    }


def coverage_matrix(financials: pd.DataFrame, companies: pd.DataFrame) -> pd.DataFrame:
    """Nombre d'années disponibles par société (lignes) et indicateur (colonnes).

    Toutes les sociétés du périmètre apparaissent, avec 0 si elles n'ont aucune
    donnée vérifiée.
    """
    counts = (
        financials.groupby(["issuer", "indicator"])["observation_year"]
        .nunique()
        .unstack(fill_value=0)
    )
    ordered = [code for code in INDICATOR_LABELS if code in counts.columns]
    ordered += sorted(set(counts.columns) - set(ordered))
    counts = counts.reindex(index=companies["issuer"], columns=ordered, fill_value=0)
    counts.index.name = "issuer"
    counts.columns.name = "indicator"
    return counts.astype(int)


def companies_without_data(
    financials: pd.DataFrame, companies: pd.DataFrame
) -> list[str]:
    """Sociétés du périmètre sans aucune valeur vérifiée."""
    covered = set(financials["company_id"])
    return sorted(companies.loc[~companies["company_id"].isin(covered), "issuer"])


def load_hcp_monthly(
    connection: duckdb.DuckDBPyConnection, category: str = "Indice Général"
) -> pd.DataFrame:
    """Indice HCP des prix à la consommation (base 100 en 2017), mensuel."""
    frame = connection.execute(
        """
        SELECT observation_date, CAST(value AS DOUBLE) AS cpi_index
        FROM v_hcp_monthly_trend
        WHERE category = ? AND value IS NOT NULL
        ORDER BY observation_date
        """,
        [category],
    ).df()
    frame["observation_date"] = pd.to_datetime(frame["observation_date"])
    return frame


def load_worldbank_annual(connection: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Croissance du PIB et inflation annuelles du Maroc (Banque mondiale), en %."""
    frame = connection.execute(
        """
        SELECT CAST(observation_year AS INTEGER) AS observation_year,
               indicator,
               CAST(value AS DOUBLE) AS value_pct
        FROM v_worldbank_annual_trend
        WHERE country = 'MAR'
        """
    ).df()
    wide = frame.pivot(
        index="observation_year", columns="indicator", values="value_pct"
    )
    wide.columns.name = None
    return wide.sort_index()
