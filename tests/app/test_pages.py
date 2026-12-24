"""Les pages s'affichent sans erreur et montrent les bons chiffres (AppTest)."""

from __future__ import annotations

import html
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from moroccan_markets_ai.agent.agent import ask as REAL_ASK
from moroccan_markets_ai.analysis import snapshot

REAL_SNAPSHOT = snapshot.SNAPSHOT_PATH
requires_real_snapshot = pytest.mark.skipif(
    not REAL_SNAPSHOT.is_file(),
    reason="Snapshot absent : lancer scripts/export_snapshot.py",
)

APP_DIR = Path(__file__).parents[2] / "app"
HOME = str(APP_DIR / "Home.py")
COMPANY_PAGE = "views/company.py"  # relatif au script principal
CHAT_PAGE = "views/chat.py"
TIMEOUT = 60


def _app(monkeypatch, path: Path) -> AppTest:
    monkeypatch.setenv("SNAPSHOT_PATH", str(path))
    return AppTest.from_file(HOME, default_timeout=TIMEOUT)


KPI = re.compile(r"<div[^>]*>(?P<label>[^<]*)</div><div[^>]*>(?P<value>[^<]*)</div>")


def _metrics(at: AppTest) -> dict[str, str]:
    """Cartes KPI (libellé → valeur), lues dans le HTML des cartes."""
    cards = {}
    for markdown in at.markdown:
        match = KPI.fullmatch(markdown.value)
        if match:
            cards[html.unescape(match["label"])] = html.unescape(match["value"])
    return cards


def test_missing_snapshot_shows_a_clear_error(monkeypatch, tmp_path) -> None:
    at = _app(monkeypatch, tmp_path / "absent.duckdb")
    at.run()

    assert not at.exception
    assert "export_snapshot.py" in at.error[0].value


def test_synthetic_company_without_data(monkeypatch, synthetic_snapshot) -> None:
    at = _app(monkeypatch, synthetic_snapshot)
    at.run()  # st.navigation enregistre les pages au premier passage
    at.switch_page(COMPANY_PAGE).run()
    at.selectbox(key="company").set_value("gamma").run()

    assert not at.exception
    assert "Aucune donnée vérifiée" in at.info[0].value
    assert not _metrics(at)  # aucun chiffre affiché


@requires_real_snapshot
def test_overview_page(monkeypatch) -> None:
    at = _app(monkeypatch, REAL_SNAPSHOT)
    at.run()

    assert not at.exception
    assert _metrics(at) == {
        "Sociétés": "13",
        "Rapports annuels": "45",
        "Dernière période": "2025",
        "Taux de validation": "47 / 327",
    }
    captions = " ".join(caption.value for caption in at.caption)
    assert "22 apportent au moins un chiffre vérifié" in captions
    assert "47 chiffres validés sur 327 candidats extraits" in captions
    assert "chiffre d'affaires par secteur" in captions
    assert len(at.table) == 1


@requires_real_snapshot
@pytest.mark.parametrize(
    "indicator", ["REVENUE_GROWTH", "NET_INCOME_GROWTH", "EQUITY_GROWTH"]
)
def test_overview_growth_selector(monkeypatch, indicator) -> None:
    at = _app(monkeypatch, REAL_SNAPSHOT)
    at.run()
    at.button_group(key="growth_indicator").set_value(indicator).run()

    assert not at.exception


@requires_real_snapshot
def test_company_page_s2m(monkeypatch) -> None:
    at = _app(monkeypatch, REAL_SNAPSHOT)
    at.run()
    at.switch_page(COMPANY_PAGE).run()
    at.selectbox(key="company").set_value("s2m").run()

    assert not at.exception
    assert _metrics(at) == {
        "Chiffre d'affaires (2025)": "366,8 M MAD",
        "Résultat net (2025)": "32,6 M MAD",
        "Capitaux propres (2025)": "135,6 M MAD",
        "Marge nette (2025)": "8,9 %",
    }
    assert any("Non classée" in markdown.value for markdown in at.markdown)


@requires_real_snapshot
@pytest.mark.parametrize(
    "company_id",
    [
        "aradei_capital",
        "attijariwafa_bank",
        "auto_hall",
        "cosumar",
        "dari_couspate",
        "lafargeholcim_maroc",
        "lesieur_cristal",
        "managem",
        "marsa_maroc",
        "sonasid",
        "sothema",
        "stroc",
        "totalenergies_marketing_maroc",
        "wafa_assurance",
    ],
)
def test_every_company_page_renders(monkeypatch, company_id) -> None:
    at = _app(monkeypatch, REAL_SNAPSHOT)
    at.run()
    at.switch_page(COMPANY_PAGE).run()
    at.selectbox(key="company").set_value(company_id).run()

    assert not at.exception
    for value in _metrics(at).values():
        assert not value.startswith("0 ")  # jamais un zéro à la place d'une absence
        assert value == "Donnée non disponible" or len(value) <= 16  # valeur courte


def _scripted_ask(question, settings=None, **kwargs):
    """Remplace l'agent : un modèle factice exécute une vraie requête sur le snapshot."""
    from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart
    from pydantic_ai.models.function import FunctionModel

    from moroccan_markets_ai.agent.tools import connect_readonly

    sql = (
        "SELECT fiscal_year, value_mmad, pdf_file, page FROM financial_values "
        "WHERE company_id = 'sonasid' AND indicator = 'EQUITY' ORDER BY fiscal_year"
    )

    def model(messages, info):
        returns = [
            p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)
        ]
        if not returns:
            return ModelResponse(parts=[ToolCallPart("run_sql", {"sql": sql})])
        if len(returns) == 1:
            chart = {
                "kind": "line",
                "x": "fiscal_year",
                "y": "value_mmad",
                "title": "Test",
            }
            return ModelResponse(parts=[ToolCallPart("make_chart", {"chart": chart})])
        final = {
            "answer": "Capitaux propres 2025 : 1 993,20 M MAD.",
            "key_figure": "1 993,20 M MAD",
            "has_data": True,
        }
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, final)])

    connection = connect_readonly(REAL_SNAPSHOT)
    try:
        return REAL_ASK(question, model=FunctionModel(model), connection=connection)
    finally:
        connection.close()


def _chat(monkeypatch, local_available: bool = True) -> AppTest:
    from moroccan_markets_ai.agent import config as llm_config

    # Aucun appel réseau : la présence d'Ollama est simulée.
    monkeypatch.setattr(llm_config, "local_server_available", lambda s: local_available)
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    at = _app(monkeypatch, REAL_SNAPSHOT)
    at.run()
    at.switch_page(CHAT_PAGE).run()
    return at


@requires_real_snapshot
def test_chat_page_shows_demo_questions_and_score(monkeypatch) -> None:
    at = _chat(monkeypatch)

    assert not at.exception
    labels = [button.label for button in at.button]
    assert "Quel est le chiffre d'affaires de STROC en 2024 ?" in labels
    assert any("Score" in caption.value for caption in at.caption)


@requires_real_snapshot
def test_chat_answer_shows_figure_sql_and_sources(monkeypatch) -> None:
    from moroccan_markets_ai.agent import agent as agent_module

    monkeypatch.setattr(agent_module, "ask", _scripted_ask)
    at = _chat(monkeypatch)
    at.chat_input[0].set_value("Capitaux propres de Sonasid ?").run()

    assert not at.exception
    texts = " ".join(m.value for m in at.markdown)
    assert "1 993,20 M MAD" in texts
    assert "company_id = 'sonasid'" in at.code[0].value
    assert any(".pdf, p. " in m.value for m in at.markdown)  # sources affichées
    assert at.expander[0].label == "Comment j'ai obtenu ce résultat"


@requires_real_snapshot
def test_chat_rate_limit_message(monkeypatch) -> None:
    from moroccan_markets_ai.agent import agent as agent_module

    def limited(*args, **kwargs):
        raise agent_module.RateLimitReached(agent_module._rate_limit_message())

    monkeypatch.setattr(agent_module, "ask", limited)
    at = _chat(monkeypatch)
    at.chat_input[0].set_value("Question ?").run()

    assert not at.exception
    assert "10 requêtes par minute" in at.warning[0].value


@requires_real_snapshot
def test_local_mode_online_shows_message_not_error(monkeypatch) -> None:
    from moroccan_markets_ai.agent import agent as agent_module
    from moroccan_markets_ai.agent.config import LOCAL_ONLY_MESSAGE

    def must_not_be_called(*args, **kwargs):
        raise AssertionError("le modèle ne doit pas être appelé sans Ollama")

    monkeypatch.setattr(agent_module, "ask", must_not_be_called)
    at = _chat(monkeypatch, local_available=False)  # comme sur Streamlit Cloud

    assert not at.exception
    assert [c.value for c in at.get("segmented_control")]  # choix toujours visible
    assert LOCAL_ONLY_MESSAGE in at.info[0].value
    at.chat_input[0].set_value("Chiffre d'affaires de S2M en 2025 ?").run()

    assert not at.exception and not at.error
    assert any(info.value == LOCAL_ONLY_MESSAGE for info in at.info)
