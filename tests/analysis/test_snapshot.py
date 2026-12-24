from __future__ import annotations

import json

import duckdb
import pytest

from moroccan_markets_ai.analysis import dataset, snapshot

C = "CONSOLIDATED"
# Trois observations complètes de structure du bilan → le clustering tourne.
OBSERVATIONS = [
    ("alpha", 2025, 2024, "REVENUE", "1000000000", C),
    ("alpha", 2025, 2025, "REVENUE", "1200000000", C),
    ("alpha", 2025, 2025, "NET_INCOME", "120000000", C),
    ("alpha", 2025, 2025, "EQUITY", "600000000", C),
    ("alpha", 2025, 2025, "TOTAL_ASSETS", "1000000000", C),
    ("beta", 2025, 2025, "EQUITY", "100000000", C),
    ("beta", 2025, 2025, "TOTAL_ASSETS", "1000000000", C),
    ("alpha", 2025, 2024, "EQUITY", "550000000", C),
    ("alpha", 2025, 2024, "TOTAL_ASSETS", "1000000000", C),
]


@pytest.fixture
def built(make_warehouse, tmp_path):
    source = make_warehouse(OBSERVATIONS)
    pdf_sources = tmp_path / "sources.json"
    pdf_sources.write_text(
        json.dumps(
            {
                "reports": [
                    {"pdf_sha256": "a" * 64, "pdf_file": "Alpha_RFA_2025.pdf"},
                    {"pdf_sha256": "f" * 64, "pdf_file": "Autre_RFA_2024.pdf"},
                ]
            }
        ),
        encoding="utf-8",
    )
    report = tmp_path / "report.json"
    report.write_text(
        json.dumps({"stages": {"fqg": {"candidates_received": 30, "verified": 9}}}),
        encoding="utf-8",
    )
    target = tmp_path / "out" / "snapshot.duckdb"
    counts = snapshot.export_snapshot(source, target, pdf_sources, report)
    return target, counts


def test_tables_and_row_counts(built) -> None:
    target, counts = built

    assert list(counts) == list(snapshot.TABLES)
    assert counts["companies"] == 3  # GAMMA, sans donnée, est gardée
    assert counts["financial_values"] == 9
    assert counts["company_clusters"] == 3
    assert not target.with_name(target.name + ".tmp").exists()


def test_every_table_and_column_is_described_in_french(built) -> None:
    connection = snapshot.connect(built[0])

    schema = snapshot.describe_schema(connection)

    columns = connection.execute(
        "SELECT comment FROM duckdb_columns() WHERE NOT internal"
    ).fetchall()
    assert all(comment for (comment,) in columns)
    tables = connection.execute(
        "SELECT comment FROM duckdb_tables() WHERE NOT internal"
    ).fetchall()
    assert all(comment for (comment,) in tables)
    assert "  - pdf_file (VARCHAR) : Nom du rapport annuel PDF" in schema


def test_financial_values_keep_provenance_and_units(built) -> None:
    connection = snapshot.connect(built[0])
    row = connection.execute(
        "SELECT value_mad, value_mmad, pdf_file, page, indicator_label "
        "FROM financial_values WHERE company_id = 'alpha' AND fiscal_year = 2025 "
        "AND indicator = 'REVENUE'"
    ).fetchone()

    assert row == (1.2e9, 1200.0, "Alpha_RFA_2025.pdf", 7, "Chiffre d'affaires")


def test_pipeline_summary_counts_cited_reports_from_the_data(built) -> None:
    connection = snapshot.connect(built[0])
    summary = dict(
        connection.execute("SELECT metric, value FROM pipeline_summary").fetchall()
    )

    assert summary["reports_collected"] == "2"
    assert summary["reports_with_verified_data"] == "1"  # seul Alpha_RFA_2025 est cité
    assert summary["candidates_extracted"] == "30"
    assert summary["values_validated"] == "9"
    assert summary["companies_with_data"] == "2"
    assert summary["last_year"] == "2025"


def test_companies_without_cluster_are_not_classified(built) -> None:
    connection = snapshot.connect(built[0])
    rows = dict(
        connection.execute("SELECT company_id, cluster_id FROM companies").fetchall()
    )

    assert rows["gamma"] is None
    assert rows["alpha"] is not None


def test_hcp_year_on_year_change(built) -> None:
    connection = snapshot.connect(built[0])
    rows = connection.execute(
        "SELECT CAST(month AS VARCHAR), yoy_pct FROM hcp_cpi_monthly "
        "WHERE category = 'Indice Général' ORDER BY month"
    ).fetchall()

    # 118 (12/2024) → 119 (12/2025) ; le premier mois n'a pas de N-1.
    assert rows[0] == ("2024-12-01", None)
    assert rows[1][1] == pytest.approx((119 / 118 - 1) * 100)


def test_no_local_path_or_hash_is_exported(built) -> None:
    connection = snapshot.connect(built[0])
    columns = {
        name
        for (name,) in connection.execute(
            "SELECT column_name FROM duckdb_columns() WHERE NOT internal"
        ).fetchall()
    }

    assert not columns & {
        "source_file",
        "source_url",
        "source_pdf_sha256",
        "source_sha256",
    }


def test_snapshot_is_opened_read_only(built) -> None:
    connection = snapshot.connect(built[0])
    with pytest.raises(duckdb.Error):
        connection.execute("DELETE FROM companies")


def test_missing_snapshot_explains_how_to_build_it(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("SNAPSHOT_PATH", raising=False)
    with pytest.raises(FileNotFoundError, match="export_snapshot.py"):
        snapshot.connect(tmp_path / "absent.duckdb")


def test_snapshot_path_can_be_set_by_environment(built, monkeypatch) -> None:
    monkeypatch.setenv("SNAPSHOT_PATH", str(built[0]))
    assert snapshot.connect().execute("SELECT count(*) FROM companies").fetchone() == (
        3,
    )


requires_real_snapshot = pytest.mark.skipif(
    not snapshot.SNAPSHOT_PATH.is_file() or not dataset.FQG_DATABASE.is_file(),
    reason="Snapshot ou entrepôt absent : lancer scripts/export_snapshot.py",
)


@requires_real_snapshot
def test_real_snapshot_matches_the_analysis() -> None:
    connection = snapshot.connect(snapshot.SNAPSHOT_PATH)
    counts = {
        table: connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
        for table in snapshot.TABLES
    }
    summary = dict(
        connection.execute("SELECT metric, value FROM pipeline_summary").fetchall()
    )

    assert counts == {
        "companies": 15,
        "financial_values": 60,
        "ratios": 36,
        "company_clusters": 9,
        "hcp_cpi_monthly": 354,
        "worldbank_annual": 16,
        "pipeline_summary": 10,
    }
    assert summary["reports_collected"] == "45"
    assert summary["reports_with_verified_data"] == "22"
    assert (summary["values_validated"], summary["candidates_extracted"]) == (
        "47",
        "327",
    )
    clustered = connection.execute(
        "SELECT company_name FROM companies WHERE cluster_id IS NOT NULL ORDER BY 1"
    ).fetchall()
    assert [name for (name,) in clustered] == [
        "MARSA MAROC",
        "SONASID",
        "SOTHEMA",
        "Wafa Assurance",
    ]
