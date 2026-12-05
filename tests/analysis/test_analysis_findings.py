from __future__ import annotations

import pandas as pd
import pytest

from moroccan_markets_ai.analysis import charts, dataset, findings

requires_real_warehouse = pytest.mark.skipif(
    not dataset.FQG_DATABASE.is_file(),
    reason="Entrepôt FQG absent : lancer `uv run fqg-warehouse`",
)

PDF_NAMES = {"a" * 64: "Alpha_RFA_2025.pdf"}
M = 1_000_000

# (société, exercice du rapport, année observée, indicateur, valeur MAD, périmètre)
GROWTH_OBSERVATIONS = [
    ("alpha", 2025, 2024, "REVENUE", "1000000000", "CONSOLIDATED"),
    ("alpha", 2025, 2025, "REVENUE", "1200000000", "CONSOLIDATED"),
    ("alpha", 2025, 2024, "NET_INCOME", "100000000", "CONSOLIDATED"),
    ("alpha", 2025, 2025, "NET_INCOME", "110000000", "CONSOLIDATED"),
    ("alpha", 2025, 2024, "NET_INCOME_GROUP_SHARE", "105000000", "CONSOLIDATED"),
    ("alpha", 2025, 2025, "NET_INCOME_GROUP_SHARE", "110000000", "CONSOLIDATED"),
    ("alpha", 2025, 2025, "OPERATING_INCOME", "180000000", "CONSOLIDATED"),
    # Comptes sociaux : ne doivent jamais se mélanger aux consolidés.
    ("alpha", 2025, 2024, "NET_INCOME", "999000000", "SOCIAL"),
]

PROFIT_OBSERVATIONS = [
    ("alpha", 2025, 2022, "NET_INCOME_GROUP_SHARE", "200000000", "CONSOLIDATED"),
    ("alpha", 2025, 2023, "NET_INCOME_GROUP_SHARE", "2000000", "CONSOLIDATED"),
    ("alpha", 2025, 2025, "NET_INCOME_GROUP_SHARE", "8000000", "CONSOLIDATED"),
]

BALANCE_OBSERVATIONS = [
    ("alpha", 2025, 2023, "EQUITY", "500000000", "CONSOLIDATED"),
    ("alpha", 2025, 2024, "EQUITY", "600000000", "CONSOLIDATED"),
    ("alpha", 2025, 2025, "EQUITY", "900000000", "CONSOLIDATED"),
    ("alpha", 2025, 2023, "TOTAL_LIABILITIES_AND_EQUITY", "1000000000", "CONSOLIDATED"),
    ("alpha", 2025, 2024, "TOTAL_LIABILITIES_AND_EQUITY", "1250000000", "CONSOLIDATED"),
    ("alpha", 2025, 2025, "TOTAL_LIABILITIES_AND_EQUITY", "1500000000", "CONSOLIDATED"),
]


def _financials(make_warehouse, observations):
    return dataset.load_financials(dataset.connect(make_warehouse(observations)))


# --- Données synthétiques ---------------------------------------------------


def test_growth_and_margin_uses_total_net_income(make_warehouse) -> None:
    finding = findings.growth_and_margin(
        _financials(make_warehouse, GROWTH_OBSERVATIONS), PDF_NAMES, "alpha"
    )
    metrics = finding.metrics

    assert metrics["revenue_growth_pct"] == pytest.approx(20.0)
    # Le résultat social (999 M) est ignoré : 100 M → 110 M en consolidé.
    assert metrics["net_income_growth_pct"] == pytest.approx(10.0)
    assert metrics["net_income_group_share_growth_pct"] == pytest.approx(
        (110 - 105) / 105 * 100
    )
    assert metrics["net_margin_pct"] == pytest.approx({2024: 10.0, 2025: 110 / 12})
    assert metrics["group_share_above_total_years"] == [2024]


def test_a_ratio_exists_only_when_both_terms_exist(make_warehouse) -> None:
    financials = _financials(make_warehouse, GROWTH_OBSERVATIONS)
    finding = findings.growth_and_margin(financials, PDF_NAMES, "alpha")

    # Résultat d'exploitation 2024 absent : pas de marge 2024, pas de croissance.
    assert finding.metrics["operating_margin_pct"] == pytest.approx({2025: 15.0})
    assert pd.isna(finding.table.loc[2024, "OPERATING_INCOME"])  # jamais imputé
    values = findings.company_values(financials, "alpha", ["OPERATING_INCOME"])
    assert findings.growth_pct(values, "OPERATING_INCOME", 2024, 2025) is None


def test_profit_trajectory_flags_rounded_values_and_joins_inflation(
    make_warehouse,
) -> None:
    connection = dataset.connect(make_warehouse(PROFIT_OBSERVATIONS))
    finding = findings.profit_trajectory(
        dataset.load_financials(connection),
        PDF_NAMES,
        dataset.load_worldbank_annual(connection),
        company_id="alpha",
    )
    metrics = finding.metrics

    assert (metrics["first_year"], metrics["last_year"]) == (2022, 2025)
    assert metrics["change_over_period_pct"] == pytest.approx(-96.0)
    # 2024 manque : la variation suivante compare 2023 à 2025, années consécutives
    # de la série disponible, et rien n'est interpolé.
    assert metrics["yearly_change_pct"] == pytest.approx({2023: -99.0, 2025: 300.0})
    assert metrics["rounded_to_million"] is True
    assert metrics["inflation_pct"] == {2025: 0.7}


def test_profit_trajectory_detects_values_not_rounded_to_the_million(
    make_warehouse,
) -> None:
    observations = [*PROFIT_OBSERVATIONS[:2]]
    observations.append(
        ("alpha", 2025, 2025, "NET_INCOME_GROUP_SHARE", "8500000", "CONSOLIDATED")
    )
    finding = findings.profit_trajectory(
        _financials(make_warehouse, observations), PDF_NAMES, company_id="alpha"
    )

    assert finding.metrics["rounded_to_million"] is False
    assert "inflation_pct" not in finding.metrics


def test_balance_sheet_strength(make_warehouse) -> None:
    finding = findings.balance_sheet_strength(
        _financials(make_warehouse, BALANCE_OBSERVATIONS), PDF_NAMES, "alpha"
    )
    metrics = finding.metrics

    assert metrics["equity_growth_over_period_pct"] == pytest.approx(80.0)
    assert metrics["equity_growth_last_year_pct"] == pytest.approx(50.0)
    assert metrics["balance_sheet_growth_last_year_pct"] == pytest.approx(20.0)
    assert metrics["equity_ratio_pct"] == pytest.approx(
        {2023: 50.0, 2024: 48.0, 2025: 60.0}
    )
    assert metrics["equity_ratio_range_pts"] == pytest.approx(12.0)


def test_sources_cite_pdf_and_page(make_warehouse) -> None:
    finding = findings.balance_sheet_strength(
        _financials(make_warehouse, BALANCE_OBSERVATIONS), PDF_NAMES, "alpha"
    )

    assert finding.issuer == "ALPHA"
    assert finding.source_lines() == [
        "Alpha_RFA_2025.pdf p. 7 (Capitaux propres, Total passif ; 2023, 2024, 2025)"
    ]


def test_unknown_pdf_or_missing_company_is_an_error(make_warehouse) -> None:
    financials = _financials(make_warehouse, BALANCE_OBSERVATIONS)

    with pytest.raises(ValueError, match="PDF source inconnu"):
        findings.balance_sheet_strength(financials, {}, "alpha")
    with pytest.raises(ValueError, match="Aucune valeur pour gamma"):
        findings.balance_sheet_strength(financials, PDF_NAMES, "gamma")


def test_charts_are_built_from_the_findings(make_warehouse) -> None:
    # Un seul entrepôt : un jeu de données par société.
    observations = [
        *GROWTH_OBSERVATIONS,
        *[("beta", *row[1:]) for row in PROFIT_OBSERVATIONS],
        *[("gamma", *row[1:]) for row in BALANCE_OBSERVATIONS],
    ]
    financials = _financials(make_warehouse, observations)
    growth = findings.growth_and_margin(financials, PDF_NAMES, "alpha")
    profit = findings.profit_trajectory(financials, PDF_NAMES, company_id="beta")
    balance = findings.balance_sheet_strength(financials, PDF_NAMES, "gamma")

    growth_figure = charts.growth_bars(growth)
    assert list(growth_figure.data[0].y) == pytest.approx([1000, 1200])
    assert list(growth_figure.data[1].y) == pytest.approx([100, 110])

    profit_figure = charts.profit_trajectory_chart(profit)
    # Le résultat seul : une seule série et aucun second axe (pas d'inflation).
    assert len(profit_figure.data) == 1
    assert "yaxis2" not in profit_figure.layout.to_plotly_json()
    assert list(profit_figure.data[0].y) == pytest.approx([200, 2, 8])

    balance_figure = charts.balance_sheet_chart(balance)
    assert list(balance_figure.data[2].y) == pytest.approx([50.0, 48.0, 60.0])
    # Mise en page : place pour les titres des panneaux, milliers « 1 000 ».
    for figure in (growth_figure, balance_figure):
        assert figure.layout.margin.t == 100
        assert figure.layout.title.yref == "container"
        assert figure.layout.title.yanchor == "top"
    assert balance_figure.layout.yaxis.tickformat == ",.0f"
    assert balance_figure.layout.separators == ", "
    assert len(balance_figure.layout.annotations[1].text) <= 45


# --- Vraie base : chaque chiffre cité dans le notebook ----------------------


@pytest.fixture(scope="module")
def real():
    connection = dataset.connect()
    financials = dataset.load_financials(connection)
    worldbank = dataset.load_worldbank_annual(connection)
    pdf_names = findings.load_pdf_names()
    return {
        "s2m": findings.growth_and_margin(financials, pdf_names),
        "lesieur": findings.profit_trajectory(financials, pdf_names, worldbank),
        "sothema": findings.balance_sheet_strength(financials, pdf_names),
    }


def _m(value: float) -> float:
    return round(value / M, 2)


@requires_real_warehouse
def test_real_s2m_growth(real) -> None:
    finding = real["s2m"]
    table, metrics = finding.table, finding.metrics

    assert _m(table.loc[2024, "REVENUE"]) == 312.71
    assert _m(table.loc[2025, "REVENUE"]) == 366.85
    assert _m(table.loc[2024, "NET_INCOME"]) == 28.46
    assert _m(table.loc[2025, "NET_INCOME"]) == 32.56
    assert _m(table.loc[2024, "NET_INCOME_GROUP_SHARE"]) == 29.41
    assert _m(table.loc[2025, "OPERATING_INCOME"]) == 53.86
    assert round(metrics["revenue_growth_pct"], 1) == 17.3
    assert round(metrics["net_income_growth_pct"], 1) == 14.4
    assert round(metrics["net_income_group_share_growth_pct"], 1) == 10.7
    assert {y: round(v, 1) for y, v in metrics["net_margin_pct"].items()} == {
        2024: 9.1,
        2025: 8.9,
    }
    assert {y: round(v, 1) for y, v in metrics["operating_margin_pct"].items()} == {
        2025: 14.7
    }
    assert metrics["group_share_above_total_years"] == [2024]
    assert finding.source_lines()[0].startswith("S2M_RFA_2024.pdf p. 27")
    assert finding.source_lines()[1].startswith("S2M_RFA_2025.pdf p. 25")


@requires_real_warehouse
def test_real_lesieur_cristal_profit_trajectory(real) -> None:
    finding = real["lesieur"]
    metrics = finding.metrics

    assert (finding.table["NET_INCOME_GROUP_SHARE"] / M).tolist() == [206, 2, 24, 8]
    assert round(metrics["change_over_period_pct"], 1) == -96.1
    assert round(metrics["yearly_change_pct"][2023], 1) == -99.0
    assert metrics["rounded_to_million"] is True
    assert {y: round(v, 1) for y, v in metrics["inflation_pct"].items()} == {
        2022: 6.7,
        2023: 6.1,
        2024: 1.0,
        2025: 0.7,
    }
    assert [line.split(" (")[0] for line in finding.source_lines()] == [
        "Lesieur_Cristal_RFA_2023.pdf p. 68",
        "LesieurCristal_RFA_2024.pdf p. 80",
        "Lesieur_Cristal_RFA_2025.pdf p. 81",
    ]


@requires_real_warehouse
def test_real_sothema_balance_sheet(real) -> None:
    finding = real["sothema"]
    table, metrics = finding.table, finding.metrics

    assert _m(table.loc[2022, "EQUITY"]) == 1433.68
    assert _m(table.loc[2024, "EQUITY"]) == 1707.31
    assert _m(table.loc[2025, "EQUITY"]) == 2649.68
    assert _m(table.loc[2024, "TOTAL_LIABILITIES_AND_EQUITY"]) == 3182.05
    assert _m(table.loc[2025, "TOTAL_LIABILITIES_AND_EQUITY"]) == 4607.25
    assert round(metrics["equity_growth_last_year_pct"], 1) == 55.2
    assert round(metrics["equity_growth_over_period_pct"], 1) == 84.8
    assert round(metrics["balance_sheet_growth_last_year_pct"], 1) == 44.8
    assert {y: round(v, 1) for y, v in metrics["equity_ratio_pct"].items()} == {
        2022: 58.0,
        2023: 55.2,
        2024: 53.7,
        2025: 57.5,
    }
    assert [line.split(" (")[0] for line in finding.source_lines()] == [
        "Sothema_RFA_2023.pdf p. 129",
        "Sothema_RFA_2024.pdf p. 73",
        "Sothema_RFA_2025.pdf p. 63",
    ]
