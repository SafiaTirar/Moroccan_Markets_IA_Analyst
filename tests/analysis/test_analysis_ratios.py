from __future__ import annotations

import pytest

from moroccan_markets_ai.analysis import dataset, findings, ratios

requires_real_warehouse = pytest.mark.skipif(
    not dataset.FQG_DATABASE.is_file(),
    reason="Entrepôt FQG absent : lancer `uv run fqg-warehouse`",
)

PDF_NAMES = {"a" * 64: "Test_RFA_2025.pdf"}
C, S = "CONSOLIDATED", "SOCIAL"

# alpha et gamma : « Industrie » ; beta : « Banques » (voir conftest.py).
OBSERVATIONS = [
    # alpha 2024 : résultat total ET part du groupe → le total est utilisé.
    ("alpha", 2025, 2024, "REVENUE", "1000", C),
    ("alpha", 2025, 2024, "NET_INCOME", "100", C),
    ("alpha", 2025, 2024, "NET_INCOME_GROUP_SHARE", "90", C),
    ("alpha", 2025, 2024, "EQUITY", "500", C),
    ("alpha", 2025, 2024, "TOTAL_ASSETS", "2000", C),
    ("alpha", 2025, 2024, "TOTAL_LIABILITIES_AND_EQUITY", "2000", C),
    # alpha 2025 : part du groupe seule, pas de capitaux propres.
    ("alpha", 2025, 2025, "REVENUE", "1200", C),
    ("alpha", 2025, 2025, "NET_INCOME_GROUP_SHARE", "60", C),
    # beta (banque) : un « chiffre d'affaires » ne donne jamais de marge nette.
    ("beta", 2025, 2025, "REVENUE", "800", C),
    ("beta", 2025, 2025, "BANKING_NET_REVENUE", "400", C),
    ("beta", 2025, 2025, "NET_INCOME", "100", C),
    # gamma : résultat social et capitaux propres consolidés → pas de ROE.
    ("gamma", 2025, 2025, "NET_INCOME", "50", S),
    ("gamma", 2025, 2025, "EQUITY", "250", C),
    ("gamma", 2025, 2025, "TOTAL_LIABILITIES_AND_EQUITY", "1000", C),
    # gamma : 2022 et 2024 ne sont pas consécutives → pas de croissance.
    ("gamma", 2025, 2022, "REVENUE", "100", C),
    ("gamma", 2025, 2024, "REVENUE", "150", C),
]


@pytest.fixture
def table(make_warehouse):
    financials = dataset.load_financials(dataset.connect(make_warehouse(OBSERVATIONS)))
    return ratios.compute_ratios(financials, PDF_NAMES)


def _get(table, company, ratio, year):
    rows = table[
        (table["company_id"] == company)
        & (table["ratio"] == ratio)
        & (table["observation_year"] == year)
    ]
    assert len(rows) <= 1
    return None if rows.empty else rows.iloc[0]


def test_net_margin_uses_total_net_income_then_group_share(table) -> None:
    margin_2024 = _get(table, "alpha", "NET_MARGIN", 2024)
    margin_2025 = _get(table, "alpha", "NET_MARGIN", 2025)

    assert margin_2024["value_pct"] == pytest.approx(10.0)
    assert margin_2024["numerator_indicator"] == "NET_INCOME"
    assert margin_2025["value_pct"] == pytest.approx(5.0)
    assert margin_2025["numerator_indicator"] == "NET_INCOME_GROUP_SHARE"


def test_roe_needs_equity_of_the_same_year_and_perimeter(table) -> None:
    roe_2024 = _get(table, "alpha", "ROE", 2024)

    assert roe_2024["value_pct"] == pytest.approx(20.0)
    assert roe_2024["denominator_indicator"] == "EQUITY"
    assert _get(table, "alpha", "ROE", 2025) is None  # pas de CP 2025
    assert _get(table, "gamma", "ROE", 2025) is None  # social ≠ consolidé


def test_equity_ratio_uses_total_assets_then_total_liabilities(table) -> None:
    alpha = _get(table, "alpha", "EQUITY_RATIO", 2024)
    gamma = _get(table, "gamma", "EQUITY_RATIO", 2025)

    assert alpha["value_pct"] == pytest.approx(25.0)
    assert alpha["denominator_indicator"] == "TOTAL_ASSETS"
    assert gamma["value_pct"] == pytest.approx(25.0)
    assert gamma["denominator_indicator"] == "TOTAL_LIABILITIES_AND_EQUITY"


def test_banks_get_a_sector_ratio_and_no_net_margin(table) -> None:
    sector = _get(table, "beta", "NET_INCOME_TO_SECTOR_REVENUE", 2025)

    assert _get(table, "beta", "NET_MARGIN", 2025) is None
    assert sector["value_pct"] == pytest.approx(25.0)
    assert sector["denominator_indicator"] == "BANKING_NET_REVENUE"
    assert _get(table, "alpha", "NET_INCOME_TO_SECTOR_REVENUE", 2024) is None


def test_growth_compares_the_same_indicator_on_consecutive_years(table) -> None:
    revenue = _get(table, "alpha", "REVENUE_GROWTH", 2025)
    net_income = _get(table, "alpha", "NET_INCOME_GROWTH", 2025)

    assert revenue["value_pct"] == pytest.approx(20.0)
    # 2025 n'a que la part du groupe : on compare la part du groupe des deux
    # années (90 → 60), jamais le résultat total 2024 à la part du groupe 2025.
    assert net_income["value_pct"] == pytest.approx(-100 / 3)
    assert net_income["numerator_indicator"] == "NET_INCOME_GROUP_SHARE"
    assert net_income["denominator_indicator"] == "NET_INCOME_GROUP_SHARE"
    assert _get(table, "gamma", "REVENUE_GROWTH", 2024) is None


def test_every_ratio_keeps_the_provenance_of_both_terms(table) -> None:
    assert not table.empty
    assert (table["numerator_source"] == "Test_RFA_2025.pdf p. 7").all()
    assert (table["denominator_source"] == "Test_RFA_2025.pdf p. 7").all()
    assert table["ratio"].isin(ratios.DEFINITIONS_BY_CODE).all()


def test_unknown_pdf_is_an_error(make_warehouse) -> None:
    financials = dataset.load_financials(dataset.connect(make_warehouse(OBSERVATIONS)))
    with pytest.raises(ValueError, match="PDF source inconnu"):
        ratios.compute_ratios(financials, {})


def test_definitions_document_the_choices_and_limits() -> None:
    definitions = ratios.definitions_table().set_index("Code")

    assert list(definitions.index) == [d.code for d in ratios.DEFINITIONS]
    roe = definitions.loc["ROE"]
    assert "part du groupe" in roe["Limites"]
    assert "fin d'année" in roe["Limites"]
    assert "part du groupe" in definitions.loc["NET_MARGIN", "Limites"]
    assert definitions.loc["NET_MARGIN", "Sociétés"].startswith("Hors banques")


def test_ratio_matrix(table) -> None:
    matrix = ratios.ratio_matrix(table)

    assert matrix.loc[("ALPHA", "Consolidé", 2024), "Marge nette"] == pytest.approx(
        10.0
    )
    assert "Croissance du chiffre d'affaires" not in matrix.columns
    growth = ratios.ratio_matrix(table, kind="growth")
    assert list(growth.columns) == [
        "Croissance du chiffre d'affaires",
        "Croissance du résultat net",
    ]


# --- Vraie base : chaque ratio cité dans le notebook ------------------------


@pytest.fixture(scope="module")
def real():
    connection = dataset.connect()
    return ratios.compute_ratios(
        dataset.load_financials(connection), findings.load_pdf_names()
    )


EXPECTED = [
    # (société, ratio, année, valeur arrondie, numérateur utilisé)
    ("s2m", "NET_MARGIN", 2024, 9.1, "NET_INCOME"),
    ("s2m", "NET_MARGIN", 2025, 8.9, "NET_INCOME"),
    ("s2m", "OPERATING_MARGIN", 2025, 14.7, "OPERATING_INCOME"),
    ("s2m", "ROE", 2025, 24.0, "NET_INCOME"),
    ("s2m", "REVENUE_GROWTH", 2025, 17.3, "REVENUE"),
    ("s2m", "NET_INCOME_GROWTH", 2025, 14.4, "NET_INCOME"),
    ("sonasid", "NET_MARGIN", 2022, 1.8, "NET_INCOME_GROUP_SHARE"),
    ("sonasid", "NET_MARGIN", 2023, 1.3, "NET_INCOME_GROUP_SHARE"),
    ("sonasid", "OPERATING_MARGIN", 2022, 3.3, "OPERATING_INCOME"),
    ("sonasid", "OPERATING_MARGIN", 2023, 2.3, "OPERATING_INCOME"),
    ("sonasid", "ROE", 2023, 3.6, "NET_INCOME_GROUP_SHARE"),
    ("sonasid", "EQUITY_RATIO", 2023, 37.2, "EQUITY"),
    ("sonasid", "EQUITY_RATIO", 2024, 35.4, "EQUITY"),
    ("sonasid", "EQUITY_RATIO", 2025, 36.7, "EQUITY"),
    ("sonasid", "REVENUE_GROWTH", 2023, 2.2, "REVENUE"),
    ("sonasid", "NET_INCOME_GROWTH", 2023, -24.3, "NET_INCOME_GROUP_SHARE"),
    ("sothema", "EQUITY_RATIO", 2022, 58.0, "EQUITY"),
    ("sothema", "EQUITY_RATIO", 2023, 55.2, "EQUITY"),
    ("sothema", "EQUITY_RATIO", 2024, 53.7, "EQUITY"),
    ("sothema", "EQUITY_RATIO", 2025, 57.5, "EQUITY"),
    ("sothema", "EQUITY_GROWTH", 2025, 55.2, "EQUITY"),
    ("marsa_maroc", "EQUITY_RATIO", 2023, 37.8, "EQUITY"),
    ("wafa_assurance", "EQUITY_RATIO", 2023, 14.7, "EQUITY"),
    ("wafa_assurance", "ROE", 2023, 7.1, "NET_INCOME_GROUP_SHARE"),
    ("wafa_assurance", "NET_INCOME_TO_SECTOR_REVENUE", 2025, 12.1, "NET_INCOME"),
    ("attijariwafa_bank", "NET_INCOME_TO_SECTOR_REVENUE", 2025, 35.4, "NET_INCOME"),
    ("lafargeholcim_maroc", "ROE", 2022, 13.2, "NET_INCOME"),
    ("lafargeholcim_maroc", "NET_INCOME_GROWTH", 2023, 6.5, "NET_INCOME"),
    ("managem", "NET_INCOME_GROWTH", 2024, 20.5, "NET_INCOME_GROUP_SHARE"),
    ("lesieur_cristal", "NET_INCOME_GROWTH", 2023, -99.0, "NET_INCOME_GROUP_SHARE"),
]


@requires_real_warehouse
def test_real_company_ids_exist(real) -> None:
    assert {company for company, *_ in EXPECTED} <= set(real["company_id"])


@requires_real_warehouse
@pytest.mark.parametrize(
    ("company", "ratio", "year", "expected", "numerator"), EXPECTED
)
def test_real_ratio_values(real, company, ratio, year, expected, numerator) -> None:
    row = _get(real, company, ratio, year)

    assert row is not None, f"{company} {ratio} {year} absent"
    assert round(row["value_pct"], 1) == expected
    assert row["numerator_indicator"] == numerator


@requires_real_warehouse
def test_real_table_size_and_scope(real) -> None:
    assert len(real) == 36
    level = real[
        real["ratio"].isin([d.code for d in ratios.DEFINITIONS if d.kind == "level"])
    ]
    assert level["company_id"].nunique() == 7
    # Holcim Maroc n'a que des comptes sociaux ; tous les autres ratios sont consolidés.
    assert set(real.loc[real["accounting_perimeter"] == "SOCIAL", "company_id"]) == {
        "lafargeholcim_maroc"
    }
    # Les sociétés financières n'ont jamais de marge nette « industrielle ».
    financial = real["sector"].isin(ratios.NON_INDUSTRIAL_SECTORS)
    assert (
        not real.loc[financial, "ratio"].isin(["NET_MARGIN", "OPERATING_MARGIN"]).any()
    )


@requires_real_warehouse
def test_real_coverage_of_ratios(real) -> None:
    financials = dataset.load_financials(dataset.connect())

    assert real["company_id"].nunique() == 9
    assert set(financials["issuer"]) - set(real["issuer"]) == {
        "ARADEI CAPITAL",
        "AUTO HALL",
        "COSUMAR",
        "DARI COUSPATE",
    }
    # Seule Sonasid 2023 a les quatre ratios de niveau applicables à un industriel
    # (marge nette, marge d'exploitation, ROE, autonomie) ; puis S2M 2025 en a trois.
    level_codes = [d.code for d in ratios.DEFINITIONS if d.kind == "level"]
    level = real[real["ratio"].isin(level_codes)]
    counts = level.groupby(["company_id", "observation_year"])["ratio"].nunique()
    assert counts[counts == 4].index.tolist() == [("sonasid", 2023)]
    assert counts[counts == 3].index.tolist() == [("s2m", 2025)]
