from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from moroccan_markets_ai.analysis import charts, clustering, dataset, findings, ratios

requires_real_warehouse = pytest.mark.skipif(
    not dataset.FQG_DATABASE.is_file(),
    reason="Entrepôt FQG absent : lancer `uv run fqg-warehouse`",
)

PDF_NAMES = {"a" * 64: "Test_RFA_2025.pdf"}
C = "CONSOLIDATED"
FINANCIAL_SECTORS = ("Assurances", "Banques", "Immobilier")

# alpha et gamma : « Industrie » ; beta : « Banques » (voir conftest.py).
OBSERVATIONS = [
    ("alpha", 2025, 2023, "EQUITY", "500", C),
    ("alpha", 2025, 2023, "TOTAL_ASSETS", "1000", C),
    ("alpha", 2025, 2024, "EQUITY", "600", C),
    ("alpha", 2025, 2024, "TOTAL_ASSETS", "1000", C),
    # Total actif ET total passif : le total actif est utilisé.
    ("alpha", 2025, 2024, "TOTAL_LIABILITIES_AND_EQUITY", "1000", C),
    ("beta", 2025, 2025, "EQUITY", "100", C),
    ("beta", 2025, 2025, "TOTAL_ASSETS", "1000", C),
    ("gamma", 2025, 2025, "EQUITY", "300", C),
    ("gamma", 2025, 2025, "TOTAL_LIABILITIES_AND_EQUITY", "1000", C),
    ("gamma", 2025, 2024, "EQUITY", "250", C),  # pas de total 2024 : exclue
]


def _inputs(make_warehouse, observations=OBSERVATIONS):
    connection = dataset.connect(make_warehouse(observations))
    financials = dataset.load_financials(connection)
    return (
        financials,
        ratios.compute_ratios(financials, PDF_NAMES),
        dataset.load_companies(connection),
    )


def _two_blobs() -> pd.DataFrame:
    """Deux groupes bien séparés, en unités réelles (%, log du total en MAD)."""
    return pd.DataFrame(
        {
            "EQUITY_RATIO": [55.0, 57.0, 56.0, 20.0, 22.0, 21.0],
            clustering.LOG_TOTAL: np.log([3e9, 3.2e9, 3.1e9, 6e10, 6.4e10, 6.2e10]),
        },
        index=[f"obs {i}" for i in range(6)],
    )


# --- Variables ---------------------------------------------------------------


def test_build_features_keeps_only_complete_observations(make_warehouse) -> None:
    features = clustering.build_features(*_inputs(make_warehouse))

    assert list(features.values.index) == [
        "Alpha 2023",
        "Alpha 2024",
        "Beta 2025",
        "Gamma 2025",
    ]
    assert features.values.loc["Alpha 2024", "EQUITY_RATIO"] == pytest.approx(60.0)
    assert features.values.loc["Gamma 2025", clustering.LOG_TOTAL] == pytest.approx(
        np.log(1000)
    )
    assert features.values.notna().all().all()
    assert "Gamma 2024" not in features.values.index


def test_excluded_sectors_and_reasons(make_warehouse) -> None:
    financials, ratio_table, companies = _inputs(make_warehouse)
    features = clustering.build_features(
        financials, ratio_table, companies, exclude_sectors=FINANCIAL_SECTORS
    )

    assert "Beta 2025" not in features.values.index
    reasons = dict(features.excluded.to_numpy())
    assert reasons == {"BETA": "secteur exclu de cette variante (Banques)"}


def test_exclusion_reason_names_the_missing_indicator() -> None:
    reason = clustering._exclusion_reason(
        {"TOTAL_ASSETS", "NET_INCOME"},
        "Industrie",
        clustering.BALANCE_SHEET_FEATURES,
        (),
    )
    assert reason == "pas de capitaux propres"
    assert (
        clustering._exclusion_reason(set(), "Industrie", ("EQUITY_RATIO",), ())
        == "aucune donnée vérifiée"
    )


def test_growth_ratios_are_refused(make_warehouse) -> None:
    with pytest.raises(ValueError, match="Variable non admise"):
        clustering.build_features(*_inputs(make_warehouse), features=("EQUITY_GROWTH",))


# --- KMeans -----------------------------------------------------------------


def test_k_range_and_minimum_size() -> None:
    values = _two_blobs()

    assert clustering.run_kmeans(values).scores["k"].tolist() == [2, 3, 4, 5]
    assert clustering.run_kmeans(values.iloc[:4]).scores["k"].tolist() == [2, 3]
    with pytest.raises(ValueError, match="au moins 3"):
        clustering.run_kmeans(values.iloc[:2])


def test_two_clear_groups_with_centers_in_real_units() -> None:
    result = clustering.run_kmeans(_two_blobs())

    assert result.best_k == 2
    assert result.clear_structure
    assert "structure en groupes nette" in result.verdict()
    # Groupe 1 = autonomie la plus élevée.
    assert result.members()[1] == ["obs 0", "obs 1", "obs 2"]
    assert result.centers.loc[1, "equity_ratio_pct"] == pytest.approx(56.0)
    # Moyenne géométrique des totaux, en millions de MAD.
    expected = np.exp(np.mean(np.log([3e9, 3.2e9, 3.1e9]))) / 1e6
    assert result.centers.loc[1, "total_bilan_mmad"] == pytest.approx(expected)
    assert result.names[1].startswith(
        "Bilan financé surtout par les capitaux propres : ~56 % d'autonomie, bilan ~3"
    )
    assert result.names[2].startswith("Bilan financé surtout par d'autres ressources")


def test_ties_choose_the_smallest_k_and_low_scores_are_flagged(monkeypatch) -> None:
    monkeypatch.setattr(clustering, "silhouette_score", lambda *args: 0.3)
    result = clustering.run_kmeans(_two_blobs())

    assert result.best_k == 2
    assert not result.clear_structure
    assert result.verdict() == (
        "k = 2 (silhouette 0,30 < 0,5) : la structure en groupes est peu nette."
    )


def test_compare_partitions() -> None:
    first = pd.Series({"a": 1, "b": 1, "c": 2, "d": 2, "e": 3})
    second = pd.Series({"a": 1, "b": 1, "c": 1, "d": 2})

    comparison = clustering.compare_partitions(first, second)

    assert comparison["only_in_first"] == ["e"]
    assert comparison["blocks"] == [["a", "b"], ["c"], ["d"]]
    assert comparison["pairs_kept"] == [("a", "b")]
    assert comparison["pairs_split"] == [("c", "d")]


def test_scatter_uses_millions_on_a_log_axis_with_one_label_per_point(
    make_warehouse,
) -> None:
    features = clustering.build_features(*_inputs(make_warehouse))
    result = clustering.run_kmeans(features.values)

    figure = charts.cluster_scatter(features, result, "Titre", "Sous-titre")

    assert figure.layout.xaxis.type == "log"
    assert len(figure.data) == result.best_k
    points = {
        label: (x, y)
        for trace in figure.data
        for label, x, y in zip(trace.text, trace.x, trace.y, strict=True)
    }
    assert set(points) == set(features.values.index)
    assert points["Alpha 2024"] == pytest.approx((1000 / 1e6, 60.0))
    assert all(trace.name.startswith("Groupe ") for trace in figure.data)


# --- Vraie base : chiffres cités dans le notebook ---------------------------


@pytest.fixture(scope="module")
def real():
    connection = dataset.connect()
    financials = dataset.load_financials(connection)
    ratio_table = ratios.compute_ratios(financials, findings.load_pdf_names())
    companies = dataset.load_companies(connection)
    features_a = clustering.build_features(financials, ratio_table, companies)
    features_b = clustering.build_features(
        financials, ratio_table, companies, exclude_sectors=FINANCIAL_SECTORS
    )
    return {
        "features_a": features_a,
        "features_b": features_b,
        "a": clustering.run_kmeans(features_a.values),
        "b": clustering.run_kmeans(features_b.values),
    }


SOTHEMA = ["Sothema 2022", "Sothema 2023", "Sothema 2024", "Sothema 2025"]
SONASID_MARSA = ["Marsa Maroc 2023", "Sonasid 2023", "Sonasid 2024", "Sonasid 2025"]


@requires_real_warehouse
def test_real_option_a(real) -> None:
    result = real["a"]

    assert len(real["features_a"].values) == 9
    assert result.scores["silhouette"].round(2).tolist() == [0.63, 0.69, 0.53, 0.41]
    assert result.best_k == 3
    assert round(result.best_score, 2) == 0.69
    assert result.clear_structure
    assert result.members() == {
        1: SOTHEMA,
        2: SONASID_MARSA,
        3: ["Wafa Assurance 2023"],
    }
    centers = result.centers.round(1)
    assert centers["equity_ratio_pct"].tolist() == [56.1, 36.8, 14.7]
    assert result.centers["total_bilan_mmad"].round(0).tolist() == [3159, 5771, 64715]


@requires_real_warehouse
def test_real_option_b(real) -> None:
    result = real["b"]

    assert len(real["features_b"].values) == 8
    assert result.scores["silhouette"].round(2).tolist() == [0.68, 0.57, 0.52, 0.36]
    assert result.best_k == 2
    assert round(result.best_score, 2) == 0.68
    assert result.members() == {1: SOTHEMA, 2: SONASID_MARSA}


@requires_real_warehouse
def test_real_comparison_a_b(real) -> None:
    comparison = clustering.compare_partitions(real["a"].labels, real["b"].labels)

    assert comparison["only_in_first"] == ["Wafa Assurance 2023"]
    assert comparison["blocks"] == [SONASID_MARSA, SOTHEMA]
    assert comparison["pairs_split"] == []
    assert len(comparison["pairs_kept"]) == 12


@requires_real_warehouse
def test_real_exclusions(real) -> None:
    reasons_a = dict(real["features_a"].excluded.to_numpy())
    reasons_b = dict(real["features_b"].excluded.to_numpy())

    assert len(reasons_a) == 11
    assert reasons_a["AUTO HALL"] == "pas de capitaux propres"
    assert reasons_a["S2M"] == "pas de total actif ni total passif"
    assert reasons_a["STROC"] == "aucune donnée vérifiée"
    assert reasons_b["Wafa Assurance"] == "secteur exclu de cette variante (Assurances)"
    assert set(reasons_b) - set(reasons_a) == {"Wafa Assurance"}


# --- Lisibilité du nuage de points -----------------------------------------


def test_log_ticks_prefer_round_series_without_overlap() -> None:
    assert charts.log_ticks(1650, 97000) == [2000, 5000, 10000, 20000, 50000]
    assert charts.log_ticks(1650, 11800) == [2000, 3000, 5000, 10000]
    # Étendue très courte : la série fine est utilisée.
    assert charts.log_ticks(2400, 4100) == [2500, 3000, 4000]


def test_labels_of_a_crowded_cluster_do_not_overlap() -> None:
    x = [0.40, 0.42, 0.44]
    y = [0.50, 0.49, 0.50]
    texts = ["Sonasid 2023", "Sonasid 2024", "Sonasid 2025"]

    positions = charts.label_positions(x, y, texts)

    boxes = [
        charts.label_boxes(px, py, text, position)
        for px, py, text, position in zip(x, y, texts, positions, strict=True)
    ]
    assert len(set(positions)) == 3
    assert all(
        charts._overlap(boxes[i], boxes[j]) == 0
        for i in range(3)
        for j in range(i + 1, 3)
    )


def _scatter_layout(features, result):
    figure = charts.cluster_scatter(features, result, "t", "s")
    values = features.values
    total = np.exp(values[clustering.LOG_TOTAL]) / 1e6
    low, high = figure.layout.xaxis.range
    x = ((np.log10(total) - low) / (high - low)).tolist()
    y = (values["EQUITY_RATIO"] / figure.layout.yaxis.range[1]).tolist()
    positions = {
        label: position
        for trace in figure.data
        for label, position in zip(trace.text, trace.textposition, strict=True)
    }
    labels = list(values.index)
    boxes = [
        charts.label_boxes(x[i], y[i], labels[i], positions[labels[i]])
        for i in range(len(labels))
    ]
    m = charts.MARKER_HALF
    points = [(px - m, py - m, px + m, py + m) for px, py in zip(x, y, strict=True)]
    return figure, positions, boxes, points


@requires_real_warehouse
@pytest.mark.parametrize(
    ("variant", "ticks"),
    [
        ("a", [2000, 5000, 10000, 20000, 50000]),
        ("b", [2000, 3000, 5000, 10000]),
    ],
)
def test_real_scatter_is_readable(real, variant, ticks) -> None:
    figure, positions, boxes, points = _scatter_layout(
        real[f"features_{variant}"], real[variant]
    )

    assert list(figure.layout.xaxis.tickvals) == ticks
    assert figure.layout.xaxis.ticktext[0] == "2 000"
    n = len(boxes)
    assert all(
        charts._overlap(boxes[i], boxes[j]) == 0
        for i in range(n)
        for j in range(i + 1, n)
    )
    assert all(
        charts._overlap(boxes[i], points[j]) == 0
        for i in range(n)
        for j in range(n)
        if i != j
    )
    if variant == "a":
        # La correction demandée : Sonasid 2023 et 2025 de part et d'autre.
        assert positions["Sonasid 2023"].endswith("left")
        assert positions["Sonasid 2025"].endswith("right")
