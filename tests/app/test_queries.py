from __future__ import annotations

import pandas as pd
import pytest

from moroccan_markets_ai.analysis import snapshot
from moroccan_markets_ai.app import queries as q

REAL_SNAPSHOT = snapshot.SNAPSHOT_PATH
requires_real_snapshot = pytest.mark.skipif(
    not REAL_SNAPSHOT.is_file(),
    reason="Snapshot absent : lancer scripts/export_snapshot.py",
)

# --- Mise en forme -------------------------------------------------------------


def test_french_formatting_and_missing_values() -> None:
    assert q.format_number(1433.679) == "1\u202f433,68"
    assert q.format_mmad(366.846) == "366,85 M MAD"
    assert q.format_pct(17.3117, signed=True) == "+17,3 %"
    assert q.format_pct(-96.1165, signed=True) == "−96,1 %"
    for missing in (None, float("nan"), pd.NA):
        assert q.format_mmad(missing) == q.NOT_AVAILABLE
        assert q.format_pct(missing) == q.NOT_AVAILABLE


# --- Snapshot synthétique ------------------------------------------------------


def test_company_without_data_shows_no_value(synthetic_snapshot) -> None:
    con = snapshot.connect(synthetic_snapshot)
    table = q.companies_table(con).set_index("Société")

    assert table.loc["GAMMA", "Groupe (structure du bilan)"] == q.NO_DATA
    assert table.loc["GAMMA", "Valeurs vérifiées"] == 0
    assert table.loc["GAMMA", "Exercices"] == "—"
    assert table.loc["ALPHA", "Groupe (structure du bilan)"] == q.NOT_CLASSIFIED
    assert q.company_values(con, "gamma").empty


def test_cards_show_each_indicator_latest_value_with_its_year(
    synthetic_snapshot,
) -> None:
    con = snapshot.connect(synthetic_snapshot)
    values = q.company_values(con, "alpha")
    cards = q.latest_cards(values, q.company_ratios(con, "alpha"), "Industrie")

    assert [(c["label"], c["value"]) for c in cards] == [
        ("Chiffre d'affaires (2025)", "1\u202f200,0 M MAD"),
        ("Résultat net (2025)", "90,0 M MAD"),
        ("Capitaux propres (2024)", "500,0 M MAD"),  # pas de CP 2025 : la dernière
        ("Marge nette (2025)", "7,5 %"),
    ]


def test_cards_say_not_available_only_when_no_year_exists(synthetic_snapshot) -> None:
    con = snapshot.connect(synthetic_snapshot)
    values = q.company_values(con, "beta")
    cards = q.latest_cards(values, q.company_ratios(con, "beta"), "Banques")

    assert cards[2] == {"label": "Capitaux propres", "value": q.NOT_AVAILABLE}
    assert cards[0] == {"label": "Produit net bancaire (2025)", "value": "400,0 M MAD"}
    assert cards[3]["label"] == "RN / revenus du secteur (2025)"


def test_banks_use_sector_revenue_and_ratio(synthetic_snapshot) -> None:
    con = snapshot.connect(synthetic_snapshot)
    values = q.company_values(con, "beta")
    revenue, code = q.revenue_series(values, "Banques")
    margin, margin_code = q.margin_series(q.company_ratios(con, "beta"), "Banques")

    assert code == "BANKING_NET_REVENUE"
    assert revenue["value_mmad"].tolist() == [400.0]
    assert margin_code == "NET_INCOME_TO_SECTOR_REVENUE"
    assert margin["value_pct"].tolist() == pytest.approx([25.0])


def test_sources_table_cites_pdf_and_page(synthetic_snapshot) -> None:
    con = snapshot.connect(synthetic_snapshot)
    table = q.sources_table(q.company_values(con, "alpha"))

    assert set(table["Source"]) == {"Test_RFA_2025.pdf, p. 7"}
    assert set(table["Unité"]) == {"M MAD"}
    assert len(table) == 6


def test_unknown_growth_is_refused(synthetic_snapshot) -> None:
    with pytest.raises(ValueError, match="Croissance inconnue"):
        q.latest_growth(snapshot.connect(synthetic_snapshot), "ROE")


# --- Vrai snapshot : chiffres affichés par l'application ------------------------


@pytest.fixture(scope="module")
def real():
    return snapshot.connect(REAL_SNAPSHOT)


@requires_real_snapshot
def test_real_overview_kpis(real) -> None:
    kpis = q.overview_kpis(real)

    assert kpis["companies"]["value"] == "13"
    assert kpis["companies"]["caption"].endswith("sur 15 du périmètre")
    assert kpis["reports"]["value"] == "45"
    assert "22 apportent au moins un chiffre vérifié" in kpis["reports"]["caption"]
    assert kpis["last_period"]["value"] == "2025"
    assert kpis["validation_rate"]["label"] == "Taux de validation"
    assert (
        kpis["validation_rate"]["caption"]
        == "47 chiffres validés sur 327 candidats extraits"
    )


@requires_real_snapshot
def test_real_latest_growth(real) -> None:
    revenue = q.latest_growth(real, "REVENUE_GROWTH").set_index("company_name")
    net = q.latest_growth(real, "NET_INCOME_GROWTH").set_index("company_name")

    assert revenue["value_pct"].round(1).to_dict() == {"S2M": 17.3, "SONASID": 2.2}
    assert (
        net.loc["LESIEUR CRISTAL", "fiscal_year"] == 2025
    )  # la dernière, pas +1 100 %
    assert round(net.loc["LESIEUR CRISTAL", "value_pct"], 1) == -66.7
    assert round(net.loc["MANAGEM", "value_pct"], 1) == 20.5


@requires_real_snapshot
def test_real_inflation_series(real) -> None:
    annual, monthly = q.inflation_series(real)

    assert annual.set_index("year")["inflation_pct"].round(1).loc[
        2022:2025
    ].tolist() == [
        6.7,
        6.1,
        1.0,
        0.7,
    ]
    assert monthly["month"].min() == pd.Timestamp("2018-01-01")  # 1er mois avec un N-1


@requires_real_snapshot
def test_real_companies_table(real) -> None:
    table = q.companies_table(real).set_index("Société")

    assert len(table) == 15
    assert table.loc["STROC", "Groupe (structure du bilan)"] == q.NO_DATA
    assert table.loc["S2M", "Groupe (structure du bilan)"] == q.NOT_CLASSIFIED
    assert (
        table.loc["SOTHEMA", "Groupe (structure du bilan)"]
        == "Bilan financé surtout par les capitaux propres"
    )
    assert table.loc["SONASID", "Groupe (structure du bilan)"] == "Financement mixte"
    assert table.loc["SONASID", "Détail du groupe"] == (
        "~37 % d'autonomie, bilan ~5\u202f771 M MAD"
    )
    assert table.loc["S2M", "Détail du groupe"] == ""
    assert table.loc["SONASID", "Valeurs vérifiées"] == 12


@requires_real_snapshot
def test_real_rounded_growths_are_flagged(real) -> None:
    assert q.rounded_to_million(real, "NET_INCOME_GROWTH") == ["LESIEUR CRISTAL"]
    assert q.rounded_to_million(real, "REVENUE_GROWTH") == []


@requires_real_snapshot
def test_real_s2m_company_page(real) -> None:
    values = q.company_values(real, "s2m")
    cards = q.latest_cards(values, q.company_ratios(real, "s2m"), "Technologies")

    assert [(c["label"], c["value"]) for c in cards] == [
        ("Chiffre d'affaires (2025)", "366,8 M MAD"),
        ("Résultat net (2025)", "32,6 M MAD"),
        ("Capitaux propres (2025)", "135,6 M MAD"),
        ("Marge nette (2025)", "8,9 %"),
    ]
    sources = q.sources_table(values)
    assert len(sources) == 8
    assert "S2M_RFA_2024.pdf, p. 27" in set(sources["Source"])


@requires_real_snapshot
def test_real_sonasid_cards_mix_years(real) -> None:
    values = q.company_values(real, "sonasid")
    cards = q.latest_cards(values, q.company_ratios(real, "sonasid"), "Sidérurgie")
    revenue, _ = q.revenue_series(values, "Sidérurgie")

    assert [(c["label"], c["value"]) for c in cards] == [
        ("Chiffre d'affaires (2023)", "4\u202f995,8 M MAD"),
        ("RN part du groupe (2023)", "65,1 M MAD"),
        ("Capitaux propres (2025)", "1\u202f993,2 M MAD"),
        ("Marge nette (2023)", "1,3 %"),
    ]
    assert revenue["fiscal_year"].tolist() == [2022, 2023]
