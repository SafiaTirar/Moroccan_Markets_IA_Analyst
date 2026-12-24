"""Questions d'évaluation : réponses attendues et notation (sans modèle)."""

from __future__ import annotations

import pytest

from moroccan_markets_ai.agent import evaluation as ev
from moroccan_markets_ai.agent.tools import connect_readonly
from moroccan_markets_ai.analysis import snapshot

requires_real_snapshot = pytest.mark.skipif(
    not snapshot.SNAPSHOT_PATH.is_file(), reason="Snapshot absent"
)


def test_twenty_questions_covering_every_kind():
    assert len(ev.QUESTIONS) == 20
    assert [q.id for q in ev.QUESTIONS] == list(range(1, 21))
    kinds = {q.kind for q in ev.QUESTIONS}
    assert kinds == {
        "chiffre direct",
        "croissance",
        "comparaison",
        "classement",
        "ratio",
        "macro",
        "sans donnée",
    }
    assert 2 <= sum(q.expects_no_data for q in ev.QUESTIONS) <= 3


@requires_real_snapshot
@pytest.mark.parametrize("question", ev.QUESTIONS, ids=lambda q: f"q{q.id}")
def test_expected_answers_exist_only_when_data_exists(question):
    connection = connect_readonly()
    expected = ev.expected_answer(connection, question)
    connection.close()
    if question.expects_no_data:
        assert expected is None
    else:
        assert expected is not None
        assert all(
            expected[column] is not None for column in question.numbers + question.names
        )


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("Le CA est de 12 368,27 M MAD en 2025.", [12368.27, 2025.0]),
        ("Baisse de −7,2 %.", [-7.2]),
        ("1\u202f327,47 M MAD puis 1413.12", [1327.47, 1413.12]),
    ],
)
def test_french_numbers_are_parsed(text, numbers):
    assert ev.numbers_in(text) == numbers


def test_scoring_accepts_display_rounding_and_rejects_wrong_values():
    question = ev.QUESTIONS[0]
    expected = {"value_mmad": 366.845581}
    assert ev.score(question, expected, "366,85 M MAD en 2025", True)[0]
    assert ev.score(question, expected, "environ 366,8 M MAD", True)[0]
    assert not ev.score(question, expected, "312,71 M MAD", True)[0]


def test_scoring_checks_names_and_negative_growth():
    ranking = ev.QUESTIONS[10]
    expected = {"company_name": "SOTHEMA", "value_pct": 55.2}
    assert ev.score(ranking, expected, "Sothema : +55,2 % en 2025.", True)[0]
    assert not ev.score(ranking, expected, "Sonasid : 55,2 %.", True)[0]
    gdp = ev.QUESTIONS[16]
    assert ev.score(
        gdp, {"gdp_growth_pct": -7.178}, "Le PIB a reculé de 7,2 % en 2020.", True
    )[0]


def test_no_data_questions_require_an_explicit_refusal():
    question = ev.QUESTIONS[18]
    assert ev.score(question, None, "Je n'ai pas cette donnée vérifiée.", False)[0]
    assert not ev.score(question, None, "Le CA de STROC est de 300 M MAD.", True)[0]


def test_results_are_saved_and_reloaded(tmp_path):
    outcome = ev.QuestionOutcome(1, "ratio", "q", "1 %", "1 %", True, "ok", [], 1.0)
    path = tmp_path / ev.results_path("ollama").name
    assert path.name == "agent_evaluation_ollama.json"
    report = ev.save_results([outcome], "Local (Ollama) : qwen3:4b", path)
    assert ev.load_results(path)["score"] == report["score"] == 1


def test_rerun_replaces_questions_and_keeps_first_answer(tmp_path):
    path = tmp_path / "score.json"
    first = [
        ev.QuestionOutcome(1, "ratio", "q1", "1 %", "1 %", True, "ok", [], 1.0),
        ev.QuestionOutcome(2, "ratio", "q2", "2 %", "ERREUR", False, "erreur", [], 1.0),
    ]
    report = ev.save_results(first, "m", path)
    assert report["evaluated_at"][-6] in "+-"  # heure locale avec décalage UTC
    rerun = [ev.QuestionOutcome(2, "ratio", "q2", "2 %", "2 %", True, "ok", [], 1.0)]
    merged = ev.merge_rerun(rerun, path)
    assert merged["score"] == 2 and merged["reruns"] == [2]
    assert merged["questions"][1]["first_answer"] == "ERREUR"
    assert merged["questions"][1]["rerun"] is True


def test_partial_report_cannot_be_merged(tmp_path):
    path = tmp_path / "score.json"
    outcome = ev.QuestionOutcome(1, "ratio", "q", "1 %", "1 %", True, "ok", [], 1.0)
    ev.save_results([outcome], "m", path, partial=True)
    with pytest.raises(ValueError):
        ev.merge_rerun([outcome], path)
