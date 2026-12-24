"""Page « Chat » : questions en langage naturel, réponses tirées du snapshot.

Chaque réponse montre le chiffre, un graphique si utile, la requête SQL exécutée
et un panneau « Comment j'ai obtenu ce résultat » (outils appelés, sources).
"""

from __future__ import annotations

import os

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from moroccan_markets_ai.agent import config as llm_config
from moroccan_markets_ai.agent.agent import (
    AgentError,
    AnswerResult,
    RateLimitReached,
    ask,
)
from moroccan_markets_ai.agent.config import (
    LOCAL_ONLY_MESSAGE,
    PROVIDER_LABELS,
    LLMConfigError,
    settings_from_env,
)
from moroccan_markets_ai.agent.evaluation import QUESTIONS, load_results, results_path

DEMO_IDS = (
    1,
    6,
    11,
    16,
    19,
)  # chiffre direct, croissance, classement, macro, sans donnée
DEMO_QUESTIONS = [q.question for q in QUESTIONS if q.id in DEMO_IDS]

load_dotenv()
# Déploiement Streamlit : réglages et clé saisis dans les secrets
# (.streamlit/secrets.toml en local) ; une variable déjà définie garde la priorité.
SECRET_KEYS = ("LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "GROQ_API_KEY")
try:
    for key in SECRET_KEYS:
        if key in st.secrets and not os.environ.get(key):
            os.environ[key] = str(st.secrets[key])
except FileNotFoundError:
    pass


@st.cache_resource(show_spinner=False, max_entries=50)
def _cached_demo_answer(question: str, provider: str, model: str) -> AnswerResult:
    """Réponses aux questions de démonstration, gardées en cache (moins d'appels)."""
    return ask(question, settings_from_env(provider=provider))


def _local_available(settings) -> bool:
    """Serveur Ollama joignable ? Vérifié une fois par session (absent en ligne)."""
    key = f"local_available::{settings.base_url}"
    if key not in st.session_state:
        st.session_state[key] = llm_config.local_server_available(settings)
    return st.session_state[key]


def _answer(question: str, provider: str) -> AnswerResult:
    settings = settings_from_env(provider=provider)
    if question in DEMO_QUESTIONS:
        return _cached_demo_answer(question, provider, settings.model)
    return ask(question, settings)


def _show_answer(result: AnswerResult) -> None:
    st.markdown(result.answer)
    if result.key_figure:
        st.markdown(f"**Chiffre clé : {result.key_figure}**")
    if result.figure is not None:
        st.plotly_chart(result.figure, width="stretch")
    with st.expander("Comment j'ai obtenu ce résultat"):
        st.caption(
            f"Modèle : {result.model_label} — {result.model_requests} appel(s) au modèle"
        )
        if not result.calls:
            st.write("Aucun outil appelé : la réponse ne s'appuie sur aucune requête.")
        for index, call in enumerate(result.calls, start=1):
            st.markdown(f"**{index}. {call.tool}** — {call.outcome}")
            if call.tool == "run_sql":
                st.code(str(call.arguments["sql"]), language="sql")
            else:
                st.json(call.arguments, expanded=False)
        if result.data:
            st.markdown("**Données renvoyées par la dernière requête**")
            st.dataframe(pd.DataFrame(result.data), hide_index=True, width="stretch")
        if result.sources:
            st.markdown("**Sources**")
            st.markdown("\n".join(f"- {source}" for source in result.sources))


st.header("Chat")
st.caption(
    "Posez une question sur les chiffres vérifiés des sociétés, l'inflation ou la croissance. "
    "L'agent interroge la base en lecture seule et n'invente aucun chiffre : sans donnée "
    "vérifiée, il le dit."
)

default_provider = (os.environ.get("LLM_PROVIDER") or "ollama").strip().lower()
choice = st.segmented_control(
    "Modèle",
    options=list(PROVIDER_LABELS),
    format_func=PROVIDER_LABELS.get,
    default=default_provider if default_provider in PROVIDER_LABELS else "ollama",
    key="llm_provider",
)
provider = choice or "ollama"
unavailable_message = None  # raison affichée au lieu d'appeler le modèle
try:
    settings = settings_from_env(provider=provider)
    if settings.provider == "ollama" and not _local_available(settings):
        # En ligne (Streamlit Cloud), Ollama n'existe pas : message, jamais d'erreur.
        unavailable_message = LOCAL_ONLY_MESSAGE
        st.info(
            f"{LOCAL_ONLY_MESSAGE} Sur votre ordinateur : lancez Ollama, puis "
            f"`ollama pull {settings.model}`."
        )
    else:
        st.caption(f"Modèle utilisé : {settings.label}")
except LLMConfigError as error:
    settings = None
    unavailable_message = "Modèle indisponible (voir ci-dessus)."
    st.warning(str(error))

report = load_results(results_path(provider))
if report:
    kind = (
        f"Score partiel (échantillon de {report['total']} questions)"
        if report.get("partial")
        else "Score d'évaluation"
    )
    st.caption(
        f"{kind} : **{report['score']} / {report['total']}** questions justes "
        f"({report['model']}, {report['evaluated_at'][:10]})."
    )
else:
    st.caption(
        "Score d'évaluation : pas encore mesuré pour ce modèle (scripts/evaluate_agent.py)."
    )

st.markdown("**Questions de démonstration**")
demo_columns = st.columns(len(DEMO_QUESTIONS))
clicked = None
for column, question in zip(demo_columns, DEMO_QUESTIONS, strict=True):
    if column.button(question, width="stretch"):
        clicked = question

history: list[dict] = st.session_state.setdefault("chat_history", [])
for message in history:
    with st.chat_message(message["role"]):
        if message["role"] == "user":
            st.markdown(message["content"])
        elif message.get("result") is not None:
            _show_answer(message["result"])
        elif message["content"] == LOCAL_ONLY_MESSAGE:
            st.info(message["content"])
        else:
            st.warning(message["content"])

typed = st.chat_input("Votre question (ex. : capitaux propres de Sonasid en 2025 ?)")
question = typed or clicked
if question:
    history.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        if unavailable_message:
            message = {"role": "assistant", "content": unavailable_message}
            st.info(message["content"])
        else:
            try:
                with st.spinner("Recherche dans les données vérifiées…"):
                    result = _answer(question, provider)
                _show_answer(result)
                message = {"role": "assistant", "result": result}
            except RateLimitReached as error:
                message = {"role": "assistant", "content": str(error)}
                st.warning(message["content"])
            except AgentError as error:
                message = {"role": "assistant", "content": str(error)}
                st.error(message["content"])
        history.append(message)
