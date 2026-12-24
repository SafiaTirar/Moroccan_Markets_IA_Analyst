from __future__ import annotations

import duckdb
import pytest

from moroccan_markets_ai.analysis import dataset
from moroccan_markets_ai.data.warehouse import fqg_warehouse_pipeline

requires_real_warehouse = pytest.mark.skipif(
    not dataset.FQG_DATABASE.is_file(),
    reason="Entrepôt FQG absent : lancer `uv run fqg-warehouse`",
)


def test_analysis_reads_the_database_built_by_fqg_warehouse() -> None:
    assert dataset.FQG_DATABASE == fqg_warehouse_pipeline.DEFAULT_DATABASE


def test_connect_explains_how_to_build_a_missing_database(tmp_path) -> None:
    with pytest.raises(FileNotFoundError, match="uv run fqg-warehouse"):
        dataset.connect(tmp_path / "absent.duckdb")


def test_connection_is_read_only(make_warehouse) -> None:
    connection = dataset.connect(make_warehouse())
    with pytest.raises(duckdb.Error):
        connection.execute("DELETE FROM dim_company")


def test_one_value_per_key_from_the_latest_report(make_warehouse) -> None:
    financials = dataset.load_financials(dataset.connect(make_warehouse()))

    assert len(financials) == 4
    assert not financials.duplicated(dataset.KEY_COLUMNS).any()
    alpha_2024 = financials[
        (financials["company_id"] == "alpha")
        & (financials["observation_year"] == 2024)
        & (financials["indicator"] == "REVENUE")
    ].iloc[0]
    assert alpha_2024["value_mad"] == 1_000_500
    assert alpha_2024["report_exercise_year"] == 2025
    assert bool(alpha_2024["is_comparative"])
    assert alpha_2024["available_version_count"] == 2


def test_values_keep_their_sign_and_provenance(make_warehouse) -> None:
    financials = dataset.load_financials(dataset.connect(make_warehouse()))
    beta = financials[financials["company_id"] == "beta"].iloc[0]

    assert beta["value_mad"] == -5000
    assert beta["accounting_perimeter"] == "SOCIAL"
    assert beta["page_number"] == 7
    assert len(beta["source_pdf_sha256"]) == 64
    assert beta["verification_reference_id"].startswith("ref-")


def test_a_value_in_another_currency_is_rejected(make_warehouse) -> None:
    path = make_warehouse()
    connection = duckdb.connect(str(path))
    connection.execute(
        "INSERT INTO fact_financial_observations VALUES ('ref-x', 'alpha', 2025, "
        "'2025', 2025, false, 'EQUITY', 10, 'EUR', 1, 'CONSOLIDATED', ?, 3, 'T', 'VERIFIED')",
        ["d" * 64],
    )
    connection.close()

    with pytest.raises(dataset.AnalysisDataError, match="Devise autre que MAD"):
        dataset.load_financials(dataset.connect(path))


def test_coverage_lists_every_company_in_scope(make_warehouse) -> None:
    connection = dataset.connect(make_warehouse())
    financials = dataset.load_financials(connection)
    companies = dataset.load_companies(connection)

    coverage = dataset.coverage_matrix(financials, companies)

    assert list(coverage.index) == ["ALPHA", "BETA", "GAMMA"]
    assert coverage.loc["ALPHA", "REVENUE"] == 2
    assert coverage.loc["GAMMA"].sum() == 0
    assert list(coverage.columns[:2]) == ["REVENUE", "NET_INCOME"]
    assert dataset.companies_without_data(financials, companies) == ["GAMMA"]


def test_macro_series(make_warehouse) -> None:
    connection = dataset.connect(make_warehouse())

    hcp = dataset.load_hcp_monthly(connection)
    worldbank = dataset.load_worldbank_annual(connection)

    assert hcp["cpi_index"].tolist() == [118.0, 119.0]
    assert worldbank.loc[2025, "inflation_consumer_prices_annual_pct"] == 0.7


@requires_real_warehouse
def test_real_warehouse_matches_the_phase_2_handover() -> None:
    connection = dataset.connect()
    summary = dataset.database_summary(connection)
    financials = dataset.load_financials(connection)
    companies = dataset.load_companies(connection)

    assert summary["verified_observations"] == 70
    assert summary["current_observations"] == 47
    assert summary["comparative_observations"] == 23
    assert summary["companies_with_data"] == 13
    assert summary["selected_values"] == len(financials) == 60
    # Les 10 valeurs écartées sont d'anciennes versions d'une même clé.
    assert financials["available_version_count"].sum() == 70
    assert dataset.companies_without_data(financials, companies) == [
        "STROC",
        "TotalEnergies Marketing Maroc",
    ]
    assert set(financials["indicator"]) <= set(dataset.INDICATOR_LABELS)
