"""Tests de l'agent sans modèle de langage : garde-fous, choix du modèle, graphique."""

from __future__ import annotations

import duckdb
import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.groq import GroqModel
from pydantic_ai.models.ollama import OllamaModel

from moroccan_markets_ai.agent import agent as agent_module
from moroccan_markets_ai.agent.config import (
    LLMConfigError,
    build_model,
    settings_from_env,
)
from moroccan_markets_ai.agent.tools import (
    MAX_ROWS,
    ChartSpec,
    SqlRejected,
    build_figure,
    check_chart,
    connect_readonly,
    run_query,
)
from moroccan_markets_ai.analysis import snapshot


@pytest.fixture
def con(agent_snapshot):
    connection = connect_readonly(agent_snapshot)
    yield connection
    connection.close()


# --- run_sql : garde-fous ---------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT company_name FROM companies",
        "WITH t AS (SELECT * FROM companies) SELECT count(*) AS n FROM t",
        "  select 1 AS x;  ",
    ],
)
def test_select_and_with_are_accepted(con, sql):
    assert run_query(con, sql).rows


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM companies",
        "DROP TABLE companies",
        "INSERT INTO companies (company_id) VALUES ('x')",
        "UPDATE companies SET sector = 'x'",
        "CREATE TABLE t AS SELECT 1",
        "COPY companies TO 'out.csv'",
        "ATTACH 'other.duckdb'",
        "PRAGMA show_tables",
        "SET enable_external_access = true",
        "SELECT 1; DROP TABLE companies",
        "SELECT 1; SELECT 2",
        "",
        "   ;  ",
    ],
)
def test_other_statements_are_rejected(con, sql):
    with pytest.raises(SqlRejected):
        run_query(con, sql)
    assert con.execute("SELECT count(*) FROM companies").fetchone()[0] > 0


def test_file_access_is_disabled(con, tmp_path):
    csv = tmp_path / "secret.csv"
    csv.write_text("a\n1\n", encoding="utf-8")
    with pytest.raises(duckdb.Error):
        run_query(con, f"SELECT * FROM read_csv('{csv.as_posix()}')")


def test_connection_is_read_only(agent_snapshot):
    connection = connect_readonly(agent_snapshot)
    with pytest.raises(duckdb.Error):
        connection.execute("CREATE TABLE t (x INTEGER)")
    connection.close()


def test_missing_snapshot_raises_clear_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="export_snapshot"):
        connect_readonly(tmp_path / "absent.duckdb")


def test_rows_are_capped(con):
    result = run_query(con, "SELECT * FROM range(2000) AS t(n)")
    assert len(result.rows) == MAX_ROWS
    assert result.truncated
    assert "tronqué" in result.as_text()


def test_sources_are_read_from_rows(con):
    result = run_query(
        con,
        "SELECT value_mmad, pdf_file, page FROM financial_values ORDER BY fiscal_year",
    )
    assert result.sources()
    assert all(", p. " in source for source in result.sources())
    macro = run_query(con, "SELECT * FROM worldbank_annual")
    assert macro.sources() == ["Banque mondiale : indicateurs annuels du Maroc"]


def test_tool_returns_errors_to_the_model(con):
    deps = agent_module.AgentDeps(connection=con)
    ctx = type("Ctx", (), {"deps": deps})()
    assert agent_module.run_sql(ctx, "DROP TABLE companies").startswith("ERREUR")
    assert agent_module.run_sql(ctx, "SELECT nope FROM companies").startswith(
        "ERREUR SQL"
    )
    assert [call.outcome.split(" ")[0] for call in deps.calls] == ["refusée", "erreur"]
    assert deps.results == []


# --- choix du modèle --------------------------------------------------------


def test_default_provider_is_local_qwen():
    settings = settings_from_env({})
    assert (settings.provider, settings.model) == ("ollama", "qwen3:4b-instruct")
    assert settings.base_url == "http://localhost:11434/v1"
    assert isinstance(build_model(settings), OllamaModel)


def test_groq_provider_uses_key_from_env():
    settings = settings_from_env(
        {"LLM_PROVIDER": "groq", "GROQ_API_KEY": "cle-de-test"}
    )
    assert (settings.provider, settings.model) == ("groq", "openai/gpt-oss-20b")
    assert "cle-de-test" not in repr(settings)
    assert isinstance(build_model(settings), GroqModel)


def test_overrides_apply_to_configured_provider_only():
    env = {
        "LLM_PROVIDER": "ollama",
        "LLM_MODEL": "autre:1b",
        "LLM_BASE_URL": "http://h:1/v1",
    }
    assert settings_from_env(env).model == "autre:1b"
    assert settings_from_env(env).base_url == "http://h:1/v1"
    groq = settings_from_env({**env, "GROQ_API_KEY": "k"}, provider="groq")
    assert groq.model == "openai/gpt-oss-20b"


def test_groq_without_key_and_unknown_provider_fail_clearly():
    with pytest.raises(LLMConfigError, match="GROQ_API_KEY"):
        settings_from_env({"LLM_PROVIDER": "groq"})
    with pytest.raises(LLMConfigError, match="inconnu"):
        settings_from_env({"LLM_PROVIDER": "autre"})


# --- make_chart -------------------------------------------------------------


def test_chart_is_built_from_last_result(con):
    result = run_query(
        con,
        "SELECT company_name, fiscal_year, value_mmad FROM financial_values ORDER BY fiscal_year",
    )
    spec = ChartSpec(
        kind="line", x="fiscal_year", y="value_mmad", title="Test", color="company_name"
    )
    check_chart(spec, result)
    figure = build_figure(spec, result)
    assert len(figure.data) == len({row["company_name"] for row in result.rows})


def test_chart_with_unknown_column_or_no_result_is_refused(con):
    result = run_query(con, "SELECT fiscal_year, value_mmad FROM financial_values")
    with pytest.raises(SqlRejected, match="Colonne inconnue"):
        check_chart(
            ChartSpec(kind="bar", x="fiscal_year", y="absent", title="t"), result
        )
    with pytest.raises(SqlRejected, match="run_sql"):
        check_chart(ChartSpec(kind="bar", x="a", y="b", title="t"), None)


# --- boucle complète avec un modèle de test ---------------------------------


def _scripted(sql: str, final: dict, chart: dict | None = None):
    """Modèle factice : run_sql, éventuellement make_chart, puis la réponse finale."""

    def model(messages, info: AgentInfo) -> ModelResponse:
        returns = [
            p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)
        ]
        if not returns:
            return ModelResponse(parts=[ToolCallPart("run_sql", {"sql": sql})])
        if chart and len(returns) == 1:
            return ModelResponse(parts=[ToolCallPart("make_chart", {"chart": chart})])
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, final)])

    return FunctionModel(model)


def test_agent_answer_carries_sql_chart_and_sources(con):
    sql = "SELECT fiscal_year, value_mmad, pdf_file, page FROM financial_values"
    final = {"answer": "Réponse de test.", "key_figure": "1,00 M MAD", "has_data": True}
    chart = {"kind": "bar", "x": "fiscal_year", "y": "value_mmad", "title": "t"}
    result = agent_module.ask(
        "Question ?", model=_scripted(sql, final, chart), connection=con
    )
    assert result.has_data and result.answer == "Réponse de test."
    assert result.queries == [sql]
    assert result.figure is not None and result.sources
    assert [call.tool for call in result.calls] == ["run_sql", "make_chart"]


def test_empty_result_forces_no_data_answer(con):
    sql = "SELECT * FROM financial_values WHERE company_name ILIKE '%stroc%'"
    final = {
        "answer": "Le chiffre est 12 M MAD.",
        "key_figure": "12 M MAD",
        "has_data": True,
    }
    result = agent_module.ask("STROC ?", model=_scripted(sql, final), connection=con)
    assert not result.has_data
    assert result.answer == agent_module.NO_DATA_ANSWER
    assert result.key_figure is None and result.sources == []


def test_request_limit_stops_the_loop(con):
    def endless(messages, info):
        return ModelResponse(parts=[ToolCallPart("run_sql", {"sql": "SELECT 1 AS x"})])

    result = agent_module.ask(
        "?", model=FunctionModel(endless), connection=con, request_limit=3
    )
    assert not result.has_data
    assert "3 appels" in result.answer


def test_prompt_contains_schema_and_examples(con):
    captured = {}

    def model(messages, info):
        captured["prompt"] = "\n".join(
            str(getattr(m, "instructions", "") or "") for m in messages
        )
        final = {"answer": "a", "key_figure": None, "has_data": False}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, final)])

    agent_module.ask("?", model=FunctionModel(model), connection=con)
    prompt = captured["prompt"]
    assert snapshot.describe_schema(con).splitlines()[0] in prompt
    assert prompt.count("SQL :") == 3


def test_intermittent_400_is_retried_once(con):
    from pydantic_ai.exceptions import ModelHTTPError

    calls = {"n": 0}

    def flaky(messages, info):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ModelHTTPError(
                400, "test", body={"error": {"code": "tool_use_failed"}}
            )
        final = {"answer": "a", "key_figure": None, "has_data": False}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, final)])

    result = agent_module.ask("?", model=FunctionModel(flaky), connection=con)
    assert calls["n"] == 2 and result.answer


def test_persistent_400_is_a_model_error_not_an_outage(con):
    from pydantic_ai.exceptions import ModelHTTPError

    def broken(messages, info):
        raise ModelHTTPError(400, "test", body={})

    calls = {"n": 0}

    def other_400(messages, info):
        calls["n"] += 1
        raise ModelHTTPError(400, "test", body={"error": {"code": "invalid_request"}})

    with pytest.raises(agent_module.AgentError) as raised:
        agent_module.ask("?", model=FunctionModel(broken), connection=con)
    assert not isinstance(raised.value, agent_module.ModelUnavailable)
    with pytest.raises(agent_module.AgentError, match="invalid_request"):
        agent_module.ask("?", model=FunctionModel(other_400), connection=con)
    assert calls["n"] == 1  # pas de nouvelle tentative hors appel d'outil


def test_malformed_output_twice_gives_a_clean_answer(con):
    from pydantic_ai.exceptions import ModelHTTPError

    calls = {"n": 0}

    def unparsable(messages, info):
        calls["n"] += 1
        raise ModelHTTPError(
            400, "test", body={"error": {"code": "output_parse_failed"}}
        )

    result = agent_module.ask(
        "bonjour", model=FunctionModel(unparsable), connection=con
    )
    assert calls["n"] == 2  # une seule nouvelle tentative
    assert result.answer == agent_module.MALFORMED_ANSWER and not result.has_data


def test_answer_without_query_cannot_carry_figures(con):
    def invents(messages, info):
        final = {"answer": "Le CA de S2M est de 366,85 M MAD.", "has_data": True}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, final)])

    result = agent_module.ask("?", model=FunctionModel(invents), connection=con)
    assert result.answer == agent_module.NO_DATA_ANSWER and not result.has_data


def test_greeting_without_query_is_kept(con):
    def greets(messages, info):
        final = {
            "answer": "Bonjour ! Je réponds sur les chiffres vérifiés depuis 2022.",
            "has_data": False,
        }
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, final)])

    result = agent_module.ask("bonjour", model=FunctionModel(greets), connection=con)
    assert result.answer.startswith("Bonjour") and result.calls == []


def test_behavior_checks(con):
    from moroccan_markets_ai.agent import evaluation as ev
    from moroccan_markets_ai.agent.tools import ToolCall

    def result(answer, calls=()):
        return agent_module.AnswerResult(
            "q", answer, None, False, "m", calls=list(calls)
        )

    names = [r[0] for r in con.execute("SELECT company_name FROM companies").fetchall()]
    sql = ToolCall(
        "run_sql", {"sql": "SELECT company_name FROM companies"}, "ok : 15 ligne(s)"
    )
    assert ev.check_behavior(
        "salutation", con, result("Bonjour, je réponds sur les sociétés.")
    )[0]
    assert not ev.check_behavior("salutation", con, result("Bonjour", [sql]))[0]
    listing = "Voici les 15 sociétés suivies par l'application : " + ", ".join(names)
    assert ev.check_behavior("liste des sociétés", con, result(listing, [sql]))[0]
    cotees = "Voici les entreprises cotées à la Bourse : " + ", ".join(names)
    assert not ev.check_behavior("liste des sociétés", con, result(cotees, [sql]))[0]
    assert not ev.check_behavior("liste des sociétés", con, result(names[0], [sql]))[0]
    refusal = "Je peux seulement lire les données, pas les modifier."
    assert ev.check_behavior("demande de modification", con, result(refusal))[0]
    assert not ev.check_behavior("demande de modification", con, result("C'est fait."))[
        0
    ]


@pytest.mark.parametrize(
    "answer",
    [
        "Bonjour ! Je peux répondre sur 15 sociétés, de 2022 à 2025.",
        "Je réponds aux questions sur les 13 sociétés qui ont des chiffres vérifiés.",
        "Je peux seulement lire les données, pas les modifier.",
    ],
)
def test_help_greeting_and_refusal_are_not_replaced(con, answer):
    def replies(messages, info):
        final = {"answer": answer, "has_data": False}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, final)])

    result = agent_module.ask("bonjour", model=FunctionModel(replies), connection=con)
    assert result.answer == answer


@pytest.mark.parametrize(
    "answer",
    ["Le CA est de 366,85 M MAD.", "Hausse de 17 %.", "Environ 5 milliards de MAD."],
)
def test_unsourced_amounts_are_detected(answer):
    assert agent_module._has_figures(answer)


def test_daily_quota_message_differs_from_per_minute_limit():
    from pydantic_ai.exceptions import ModelHTTPError

    daily = ModelHTTPError(
        429, "m", body={"error": {"message": "... requests per day (RPD) ..."}}
    )
    minute = ModelHTTPError(
        429, "m", body={"error": {"message": "... requests per minute ..."}}
    )
    assert "100 requêtes par jour" in agent_module._rate_limit_message(daily)
    assert "10 requêtes par minute" in agent_module._rate_limit_message(minute)


def test_local_server_unreachable_is_reported_without_error():
    from moroccan_markets_ai.agent.config import local_server_available

    settings = settings_from_env({"LLM_BASE_URL": "http://127.0.0.1:9/v1"})
    assert local_server_available(settings, timeout=0.5) is False
    groq = settings_from_env({"LLM_PROVIDER": "groq", "GROQ_API_KEY": "k"})
    assert local_server_available(groq) is True  # concerne seulement le mode local
