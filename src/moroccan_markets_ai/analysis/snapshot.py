"""Snapshot DuckDB de l'application : les tables finales, simples et documentées.

Le snapshot (``data/snapshot.duckdb``) est la seule base lue par l'application
Streamlit et par l'agent de chat. Il est construit à partir de l'entrepôt FQG
(ouvert en lecture seule) et du package ``analysis`` :

* aucune valeur n'est imputée : une case absente de l'entrepôt reste absente ;
* chaque valeur financière garde sa provenance (nom du PDF AMMC, page) ;
* aucun chemin local (``source_file``), URL de fichier ni empreinte interne
  n'est exporté ;
* chaque table et chaque colonne porte une description en français
  (``COMMENT ON``), reprise telle quelle dans le prompt de l'agent.

La construction est atomique : la base est écrite dans un fichier temporaire
qui ne remplace l'ancien snapshot qu'après réussite.
"""

from __future__ import annotations

import json
import math
import os
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pandas as pd

from moroccan_markets_ai.analysis import dataset, findings, ratios
from moroccan_markets_ai.data.warehouse.loader import PROJECT_ROOT

SNAPSHOT_PATH = PROJECT_ROOT / "data" / "snapshot.duckdb"
PIPELINE_REPORT = PROJECT_ROOT / "data" / "warehouse" / "fqg_pipeline_report.json"

# Description de chaque table et de chaque colonne (en français).
TABLES: dict[str, dict[str, str]] = {
    "companies": {
        "_table": "Les 15 sociétés cotées du périmètre, y compris celles sans donnée vérifiée.",
        "company_id": "Identifiant de la société (clé de jointure, ex. 'sothema').",
        "company_name": "Nom de la société tel que publié (ex. 'SOTHEMA', 'Wafa Assurance').",
        "sector": "Secteur d'activité (ex. 'Banques', 'Assurances', 'Sidérurgie').",
        "has_verified_data": "Vrai si la société a au moins un chiffre financier vérifié.",
        "cluster_id": "Groupe k-means de structure du bilan (1, 2, 3) ; vide = non classée.",
        "cluster_name": "Nom lisible du groupe k-means ; vide = non classée (données insuffisantes).",
    },
    "financial_values": {
        "_table": (
            "Chiffres financiers vérifiés : une seule valeur par société, année, "
            "indicateur et périmètre, avec le PDF et la page d'où elle vient."
        ),
        "company_id": "Identifiant de la société (jointure avec companies).",
        "company_name": "Nom de la société.",
        "sector": "Secteur d'activité.",
        "fiscal_year": "Exercice comptable de la valeur (2022 à 2025).",
        "indicator": (
            "Code de l'indicateur : REVENUE, OPERATING_INCOME, NET_INCOME, "
            "NET_INCOME_GROUP_SHARE, EQUITY, TOTAL_ASSETS, TOTAL_LIABILITIES_AND_EQUITY, "
            "BANKING_NET_REVENUE, INSURANCE_REVENUE, RENTAL_INCOME, SHARE_CAPITAL, "
            "CUSTOMER_LOANS."
        ),
        "indicator_label": "Libellé français de l'indicateur (ex. 'Chiffre d'affaires').",
        "accounting_scope": "Périmètre comptable : CONSOLIDATED (consolidé) ou SOCIAL.",
        "value_mad": "Valeur en dirhams (MAD).",
        "value_mmad": "Valeur en millions de dirhams (M MAD) = value_mad / 1 000 000.",
        "is_comparative": "Vrai si la valeur vient de la colonne N-1 d'un rapport plus récent.",
        "report_year": "Exercice du rapport annuel d'où la valeur est tirée.",
        "pdf_file": "Nom du rapport annuel PDF de l'AMMC qui contient la valeur.",
        "page": "Page du PDF où figure la valeur.",
        "verification_id": "Identifiant de la vérification humaine (Financial Quality Gate).",
    },
    "ratios": {
        "_table": (
            "Ratios financiers en %, calculés seulement si les deux termes existent "
            "pour la même société, la même année et le même périmètre."
        ),
        "company_id": "Identifiant de la société.",
        "company_name": "Nom de la société.",
        "sector": "Secteur d'activité.",
        "accounting_scope": "Périmètre comptable : CONSOLIDATED ou SOCIAL.",
        "fiscal_year": "Exercice du ratio (pour une croissance : l'année N).",
        "ratio_code": (
            "Code du ratio : NET_MARGIN, OPERATING_MARGIN, ROE, EQUITY_RATIO, "
            "NET_INCOME_TO_SECTOR_REVENUE, REVENUE_GROWTH, NET_INCOME_GROWTH, EQUITY_GROWTH."
        ),
        "ratio_label": "Libellé français du ratio (ex. 'Marge nette').",
        "value_pct": "Valeur du ratio en pourcentage (ex. 8.9 = 8,9 %).",
        "numerator_indicator": "Indicateur utilisé au numérateur (pour une croissance : année N).",
        "numerator_mad": "Montant du numérateur en MAD.",
        "numerator_source": "Source du numérateur : 'nom du PDF p. N'.",
        "denominator_indicator": "Indicateur au dénominateur (pour une croissance : année N-1).",
        "denominator_mad": "Montant du dénominateur en MAD.",
        "denominator_source": "Source du dénominateur : 'nom du PDF p. N'.",
    },
    "company_clusters": {
        "_table": (
            "Groupes k-means de structure du bilan (autonomie financière et taille du "
            "bilan), une ligne par société et par année classée."
        ),
        "company_id": "Identifiant de la société.",
        "company_name": "Nom de la société.",
        "fiscal_year": "Exercice de l'observation classée.",
        "cluster_id": "Numéro du groupe (1 = autonomie financière la plus élevée).",
        "cluster_name": "Nom lisible du groupe, déduit de son centre.",
        "equity_ratio_pct": "Autonomie financière (capitaux propres / total du bilan) en %.",
        "total_balance_sheet_mmad": "Total du bilan en millions de MAD.",
    },
    "hcp_cpi_monthly": {
        "_table": "Indice des prix à la consommation du HCP, mensuel (base 100 = 2017).",
        "month": "Premier jour du mois observé.",
        "category": "Catégorie : 'Indice Général', 'Alimentation', 'Produits Non Alimentaires'.",
        "cpi_index": "Valeur de l'indice (base 100 = 2017) ; ce n'est pas un taux.",
        "yoy_pct": (
            "Glissement annuel en % = indice(mois) / indice(même mois N-1) - 1 ; "
            "vide si le mois N-1 manque."
        ),
    },
    "worldbank_annual": {
        "_table": "Indicateurs annuels du Maroc publiés par la Banque mondiale.",
        "year": "Année.",
        "gdp_growth_pct": "Croissance du PIB réel en %.",
        "inflation_pct": "Inflation annuelle (prix à la consommation) en %.",
    },
    "pipeline_summary": {
        "_table": "Chiffres clés de la collecte et de la validation des données (clé / valeur).",
        "metric": "Nom de l'indicateur de suivi.",
        "label": "Libellé français.",
        "value": "Valeur (texte).",
    },
}


READ_ONLY_CONFIG = {"enable_external_access": False, "lock_configuration": True}


def connect(path: Path | str | None = None) -> duckdb.DuckDBPyConnection:
    """Ouvre le snapshot en lecture seule (chemin : argument, ``SNAPSHOT_PATH`` ou défaut).

    Sans accès aux fichiers ni au réseau, configuration verrouillée : c'est aussi
    la connexion de l'agent (DuckDB impose la même configuration à toutes les
    connexions d'un processus vers un même fichier).
    """
    target = Path(path or os.environ.get("SNAPSHOT_PATH") or SNAPSHOT_PATH)
    if not target.is_file():
        raise FileNotFoundError(
            f"Snapshot introuvable : {target}. "
            "Construisez-le avec `uv run python scripts/export_snapshot.py`."
        )
    return duckdb.connect(str(target), read_only=True, config=READ_ONLY_CONFIG)


def build_tables(
    connection: duckdb.DuckDBPyConnection,
    pdf_names: dict[str, str],
    pipeline_report: dict | None = None,
) -> dict[str, pd.DataFrame]:
    """Les tables du snapshot, calculées depuis l'entrepôt (lecture seule)."""
    financials = dataset.load_financials(connection)
    companies = dataset.load_companies(connection)
    ratio_table = ratios.compute_ratios(financials, pdf_names)

    values = _financial_values(financials, pdf_names)
    clusters = _company_clusters(financials, ratio_table, companies)
    tables = {
        "companies": _companies(companies, financials, clusters),
        "financial_values": values,
        "ratios": _ratios(ratio_table),
        "company_clusters": clusters,
        "hcp_cpi_monthly": _hcp(connection),
        "worldbank_annual": _worldbank(connection),
    }
    tables["pipeline_summary"] = _pipeline_summary(
        tables, len(set(pdf_names.values())), pipeline_report or {}
    )
    return tables


def export_snapshot(
    source: Path | str = dataset.FQG_DATABASE,
    target: Path | str = SNAPSHOT_PATH,
    pdf_sources: Path | str = findings.PDF_SOURCES_FILE,
    pipeline_report: Path | str | None = PIPELINE_REPORT,
) -> dict[str, int]:
    """Construit le snapshot de façon atomique ; renvoie le nombre de lignes par table."""
    report = None
    if pipeline_report is not None and Path(pipeline_report).is_file():
        report = json.loads(Path(pipeline_report).read_text(encoding="utf-8"))
    source_connection = dataset.connect(source)
    try:
        tables = build_tables(
            source_connection, findings.load_pdf_names(pdf_sources), report
        )
    finally:
        source_connection.close()

    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.unlink(missing_ok=True)
    out = duckdb.connect(str(temporary))
    try:
        for name, frame in tables.items():
            out.register("frame", frame)
            out.execute(f'CREATE TABLE "{name}" AS SELECT * FROM frame')
            out.unregister("frame")
            _comment(out, name)
        out.execute("CHECKPOINT")
    finally:
        out.close()
    os.replace(temporary, target)
    return {name: len(frame) for name, frame in tables.items()}


def describe_schema(connection: duckdb.DuckDBPyConnection) -> str:
    """Schéma lisible du snapshot : une ligne par colonne, avec sa description.

    Lu depuis les commentaires de la base elle-même, pour que le prompt de
    l'agent décrive toujours le snapshot réellement ouvert.
    """
    tables = connection.execute(
        "SELECT table_name, comment FROM duckdb_tables() "
        "WHERE NOT internal AND schema_name = 'main' ORDER BY table_name"
    ).fetchall()
    lines = []
    for table, comment in tables:
        lines.append(f"Table {table} : {comment or ''}")
        for column, column_type, column_comment in connection.execute(
            "SELECT column_name, data_type, comment FROM duckdb_columns() "
            "WHERE NOT internal AND schema_name = 'main' AND table_name = ? "
            "ORDER BY column_index",
            [table],
        ).fetchall():
            lines.append(f"  - {column} ({column_type}) : {column_comment or ''}")
    return "\n".join(lines)


def _comment(connection: duckdb.DuckDBPyConnection, table: str) -> None:
    descriptions = TABLES[table]
    connection.execute(
        f'COMMENT ON TABLE "{table}" IS {_quote(descriptions["_table"])}'
    )
    columns = [row[0] for row in connection.execute(f'DESCRIBE "{table}"').fetchall()]
    missing = [column for column in columns if column not in descriptions]
    if missing:
        raise ValueError(
            f"Colonnes sans description dans {table} : {', '.join(missing)}"
        )
    for column in columns:
        connection.execute(
            f'COMMENT ON COLUMN "{table}"."{column}" IS {_quote(descriptions[column])}'
        )


def _quote(text: str) -> str:
    """Littéral SQL (COMMENT ON n'accepte pas de paramètre lié)."""
    return "'" + text.replace("'", "''") + "'"


def _financial_values(
    financials: pd.DataFrame, pdf_names: dict[str, str]
) -> pd.DataFrame:
    pdf = financials["source_pdf_sha256"].map(pdf_names)
    if pdf.isna().any():
        unknown = sorted(set(financials.loc[pdf.isna(), "source_pdf_sha256"]))
        raise ValueError(
            "PDF source inconnu pour les empreintes : " + ", ".join(unknown)
        )
    frame = pd.DataFrame(
        {
            "company_id": financials["company_id"],
            "company_name": financials["issuer"],
            "sector": financials["sector"],
            "fiscal_year": financials["observation_year"].astype(int),
            "indicator": financials["indicator"],
            "indicator_label": financials["indicator"].map(dataset.INDICATOR_LABELS),
            "accounting_scope": financials["accounting_perimeter"],
            "value_mad": financials["value_mad"].astype(float),
            "value_mmad": financials["value_mad"].astype(float) / findings.MILLION,
            "is_comparative": financials["is_comparative"].astype(bool),
            "report_year": financials["report_exercise_year"].astype(int),
            "pdf_file": pdf,
            "page": financials["page_number"].astype(int),
            "verification_id": financials["verification_reference_id"],
        }
    )
    return frame.sort_values(["company_name", "indicator", "fiscal_year"]).reset_index(
        drop=True
    )


def _ratios(ratio_table: pd.DataFrame) -> pd.DataFrame:
    return ratio_table.rename(
        columns={
            "issuer": "company_name",
            "accounting_perimeter": "accounting_scope",
            "observation_year": "fiscal_year",
            "ratio": "ratio_code",
        }
    )[[c for c in TABLES["ratios"] if c != "_table"]]


def _company_clusters(
    financials: pd.DataFrame, ratio_table: pd.DataFrame, companies: pd.DataFrame
) -> pd.DataFrame:
    """Variante A du notebook (toutes les observations complètes), ou table vide."""
    # Import local : scikit-learn ne sert qu'à construire le snapshot, pas à le lire
    # (l'application déployée ne l'installe pas).
    from moroccan_markets_ai.analysis import clustering

    columns = [c for c in TABLES["company_clusters"] if c != "_table"]
    features = clustering.build_features(financials, ratio_table, companies)
    if len(features.values) < 3:
        return pd.DataFrame(columns=columns)
    result = clustering.run_kmeans(features.values)
    meta = features.meta
    frame = pd.DataFrame(
        {
            "company_id": meta["company_id"],
            "company_name": meta["issuer"],
            "fiscal_year": meta["observation_year"].astype(int),
            "cluster_id": result.labels.astype(int),
            "cluster_name": result.labels.map(result.names),
            "equity_ratio_pct": features.values["EQUITY_RATIO"],
            "total_balance_sheet_mmad": features.values[clustering.LOG_TOTAL].map(
                math.exp
            )
            / findings.MILLION,
        }
    )
    return frame[columns].reset_index(drop=True)


def _companies(
    companies: pd.DataFrame, financials: pd.DataFrame, clusters: pd.DataFrame
) -> pd.DataFrame:
    per_company = clusters.drop_duplicates(["company_id", "cluster_id"])
    if per_company["company_id"].duplicated().any():
        raise ValueError("Une société appartient à plusieurs groupes selon l'année.")
    frame = companies.rename(columns={"issuer": "company_name"}).merge(
        per_company[["company_id", "cluster_id", "cluster_name"]],
        on="company_id",
        how="left",
    )
    frame["has_verified_data"] = frame["company_id"].isin(set(financials["company_id"]))
    frame["cluster_id"] = frame["cluster_id"].astype("Int64")
    return frame[[c for c in TABLES["companies"] if c != "_table"]]


def _hcp(connection: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    frame = connection.execute(
        """
        SELECT cur.observation_date AS month,
               cur.category,
               CAST(cur.value AS DOUBLE) AS cpi_index,
               CAST((cur.value / prev.value - 1) * 100 AS DOUBLE) AS yoy_pct
        FROM v_hcp_monthly_trend AS cur
        LEFT JOIN v_hcp_monthly_trend AS prev
          ON prev.category = cur.category
         AND prev.observation_date = cur.observation_date - INTERVAL 1 YEAR
         AND prev.value IS NOT NULL AND prev.value <> 0
        WHERE cur.value IS NOT NULL
        ORDER BY cur.category, cur.observation_date
        """
    ).df()
    frame["month"] = pd.to_datetime(
        frame["month"]
    ).dt.date  # type DATE dans le snapshot
    return frame


def _worldbank(connection: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    wide = dataset.load_worldbank_annual(connection).reset_index()
    return wide.rename(
        columns={
            "observation_year": "year",
            "gdp_growth_annual_pct": "gdp_growth_pct",
            "inflation_consumer_prices_annual_pct": "inflation_pct",
        }
    ).reindex(columns=["year", "gdp_growth_pct", "inflation_pct"])


def _pipeline_summary(
    tables: dict[str, pd.DataFrame], reports_collected: int, report: dict
) -> pd.DataFrame:
    values = tables["financial_values"]
    fqg = report.get("stages", {}).get("fqg", {})
    rows = [
        ("reports_collected", "Rapports annuels collectés", reports_collected),
        (
            "reports_with_verified_data",
            "Rapports apportant au moins un chiffre vérifié",
            values["pdf_file"].nunique(),
        ),
        (
            "candidates_extracted",
            "Candidats extraits soumis au FQG",
            fqg.get("candidates_received"),
        ),
        ("values_validated", "Chiffres validés par le FQG", fqg.get("verified")),
        ("unique_values", "Valeurs uniques utilisées", len(values)),
        ("companies_in_scope", "Sociétés du périmètre", len(tables["companies"])),
        (
            "companies_with_data",
            "Sociétés avec au moins un chiffre vérifié",
            int(tables["companies"]["has_verified_data"].sum()),
        ),
        ("first_year", "Premier exercice couvert", values["fiscal_year"].min()),
        ("last_year", "Dernier exercice couvert", values["fiscal_year"].max()),
        (
            "built_at",
            "Date de construction du snapshot (UTC)",
            datetime.now(UTC).isoformat(timespec="seconds"),
        ),
    ]
    return pd.DataFrame(
        [(metric, label, _as_text(value)) for metric, label, value in rows],
        columns=["metric", "label", "value"],
    )


def _as_text(value: object) -> str | None:
    """Valeur en texte ; un nombre entier s'écrit sans décimale, une absence reste vide."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    if isinstance(value, (int, float)) or hasattr(value, "item"):
        return str(int(value))
    return str(value)
