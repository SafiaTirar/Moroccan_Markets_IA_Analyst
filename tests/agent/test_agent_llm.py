"""Les 20 questions posées au vrai modèle : ignorées sans LLM disponible et en CI.

Lancer avec : RUN_LLM_TESTS=1 uv run pytest tests/agent/test_agent_llm.py
(le fournisseur suit LLM_PROVIDER ; le score officiel vient de scripts/evaluate_agent.py).
"""

from __future__ import annotations

import os

import pytest
from dotenv import load_dotenv

from moroccan_markets_ai.agent import evaluation as ev
from moroccan_markets_ai.agent.agent import ask
from moroccan_markets_ai.agent.config import settings_from_env
from moroccan_markets_ai.agent.tools import connect_readonly

pytestmark = pytest.mark.skipif(
    bool(os.environ.get("CI")) or os.environ.get("RUN_LLM_TESTS") != "1",
    reason="Test avec LLM : définir RUN_LLM_TESTS=1 (jamais en CI)",
)


@pytest.mark.parametrize("question", ev.QUESTIONS, ids=lambda q: f"q{q.id}")
def test_agent_answers_question(question):
    load_dotenv()
    connection = connect_readonly()
    expected = ev.expected_answer(connection, question)
    result = ask(question.question, settings_from_env(), connection=connection)
    connection.close()
    correct, reason = ev.score(question, expected, result.answer, result.has_data)
    assert correct, f"{reason} — réponse : {result.answer}"


@pytest.mark.parametrize(("kind", "question"), ev.BEHAVIOR_QUESTIONS)
def test_agent_behavior(kind, question):
    load_dotenv()
    connection = connect_readonly()
    result = ask(question, settings_from_env(), connection=connection)
    correct, reason = ev.check_behavior(kind, connection, result)
    connection.close()
    assert correct, f"{reason} — réponse : {result.answer}"
