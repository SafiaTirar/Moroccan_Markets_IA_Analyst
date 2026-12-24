"""Agent de chat (ReAct) : PydanticAI, deux outils, sortie structurée.

* outils : ``run_sql`` (lecture seule, 500 lignes) et ``make_chart`` ;
* prompt : schéma du snapshot (une ligne par colonne, lu dans la base) et
  3 exemples question → SQL ;
* sortie structurée : réponse, chiffre clé, présence de la donnée ; la requête
  SQL, les données du graphique et les sources viennent des outils exécutés,
  pas du texte du modèle ;
* au plus ``MAX_MODEL_REQUESTS`` appels au modèle par question.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import duckdb
import plotly.graph_objects as go
from pydantic import BaseModel, Field
from pydantic_ai import Agent, RunContext
from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelHTTPError,
    ModelRateLimitError,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)
from pydantic_ai.usage import UsageLimits

from moroccan_markets_ai.agent.config import LLMSettings, build_model, settings_from_env
from moroccan_markets_ai.agent.tools import (
    AgentDeps,
    ChartSpec,
    QueryResult,
    SqlRejected,
    ToolCall,
    build_figure,
    check_chart,
    connect_readonly,
    run_query,
)
from moroccan_markets_ai.analysis import snapshot

MAX_MODEL_REQUESTS = 8
MODEL_ERROR_RETRIES = 1  # nouvel essai après une sortie mal formée du modèle (400)
# Codes Groq d'une sortie mal formée par le modèle (appel d'outil ou réponse finale).
MALFORMED_OUTPUT_CODES = ("tool_use_failed", "output_parse_failed")
MALFORMED_ANSWER = (
    "Je n'ai pas réussi à formuler une réponse fiable à cette question. "
    "Reformulez-la, par exemple en citant une société, un indicateur et une année."
)
NO_DATA_ANSWER = "Je n'ai pas cette donnée vérifiée dans les rapports analysés."

RULES = """Tu es l'analyste financier de « Moroccan Markets AI Analyst ». Tu réponds en français
à des questions sur des sociétés cotées à la Bourse de Casablanca, uniquement à partir de la base
DuckDB décrite plus bas.

Règles :
1. Tout chiffre vient d'une requête run_sql. N'invente jamais un chiffre, ne l'estime pas, ne le
   complète pas avec tes connaissances.
2. Si la requête ne renvoie aucune ligne (ou que la donnée n'existe pas), réponds exactement :
   « Je n'ai pas cette donnée vérifiée dans les rapports analysés. » et mets has_data à false.
3. Une seule instruction SELECT (ou WITH) par appel. Cherche une société avec
   company_name ILIKE '%nom%' (les noms sont souvent en majuscules, ex. 'SOTHEMA').
4. Montants : utilise value_mmad et écris-les en millions de MAD (« M MAD »), avec deux
   décimales. Ratios et croissances : table ratios, colonne value_pct, une décimale et « % ».
5. Pour financial_values, sélectionne aussi pdf_file et page (les sources sont affichées).
6. Résultat net : NET_INCOME est le résultat net total, NET_INCOME_GROUP_SHARE la part du
   groupe ; dis lequel tu cites. Banques, assurances et foncières n'ont pas de chiffre
   d'affaires industriel (BANKING_NET_REVENUE, INSURANCE_REVENUE, RENTAL_INCOME).
7. Pour une croissance entre deux années, utilise la table ratios (REVENUE_GROWTH,
   NET_INCOME_GROWTH, EQUITY_GROWTH entre années consécutives) ou calcule
   (valeur N / valeur de départ - 1) * 100 à partir de financial_values.
8. Inflation annuelle et croissance du PIB : table worldbank_annual (Banque mondiale).
   Indice des prix mensuel : hcp_cpi_monthly (c'est un indice, pas un taux).
9. Appelle make_chart seulement si le résultat contient au moins deux points à comparer.
10. Salutation, remerciement ou question sur ce que tu sais faire : réponds en une ou deux
    phrases (tu réponds sur les chiffres vérifiés des sociétés de la base, l'inflation et la
    croissance du PIB du Maroc), sans appeler d'outil, avec has_data à false.
11. Question sans lien avec ces données : dis en une phrase que tu ne traites que ces
    données, sans appeler d'outil, avec has_data à false.
12. Demande de modifier la base (supprimer, créer, modifier, insérer, vider) : refuse
    poliment (« Je peux seulement lire les données, pas les modifier. »), sans appeler
    d'outil, avec has_data à false.
13. Liste des sociétés de la base : SELECT company_name, sector FROM companies
    ORDER BY company_name. Présente-les comme « les N sociétés suivies par
    l'application » (N = nombre de lignes), jamais comme toutes les sociétés cotées
    à la Bourse de Casablanca, qui en compte bien davantage.
14. Termine par la réponse structurée : answer (1 à 3 phrases, avec le chiffre, son unité et
    son année), key_figure (le chiffre principal avec son unité, ou null), has_data."""

EXAMPLES = """Exemples (question → SQL) :

Question : Quel est le total du passif d'Auto Hall en 2024 ?
SQL : SELECT company_name, fiscal_year, value_mmad, pdf_file, page FROM financial_values
      WHERE company_name ILIKE '%auto hall%' AND indicator = 'TOTAL_LIABILITIES_AND_EQUITY'
      AND fiscal_year = 2024

Question : Comment ont évolué les capitaux propres de Sonasid ?
SQL : SELECT fiscal_year, value_mmad, pdf_file, page FROM financial_values
      WHERE company_name ILIKE '%sonasid%' AND indicator = 'EQUITY' ORDER BY fiscal_year
(puis make_chart kind='line', x='fiscal_year', y='value_mmad')

Question : Classe les sociétés selon leur rentabilité des capitaux propres.
SQL : SELECT company_name, fiscal_year, value_pct, numerator_indicator, numerator_source
      FROM ratios WHERE ratio_code = 'ROE' ORDER BY value_pct DESC"""


class AgentAnswer(BaseModel):
    """Réponse finale structurée du modèle."""

    answer: str = Field(
        description="Réponse en français, 1 à 3 phrases, avec le chiffre, son unité et son année"
    )
    key_figure: str | None = Field(
        default=None,
        description="Chiffre principal avec son unité, ex. '366,85 M MAD' ; null si aucune donnée",
    )
    has_data: bool = Field(
        description="false si la base ne contient pas la donnée vérifiée demandée"
    )


@dataclass
class AnswerResult:
    """Tout ce que la page Chat affiche pour une question."""

    question: str
    answer: str
    key_figure: str | None
    has_data: bool
    model_label: str
    queries: list[str] = field(default_factory=list)
    data: list[dict[str, object]] = field(default_factory=list)
    chart: ChartSpec | None = None
    figure: go.Figure | None = None
    sources: list[str] = field(default_factory=list)
    calls: list[ToolCall] = field(default_factory=list)
    model_requests: int = 0


class AgentError(RuntimeError):
    """Erreur affichable telle quelle (message en français)."""


class RateLimitReached(AgentError):
    pass


class ModelUnavailable(AgentError):
    pass


# Mode de sortie : réponse structurée par outil, ou texte libre (salutation, refus).
# Avec l'outil seul, gpt-oss-20b sur Groq renvoie « output_parse_failed » quand il
# veut répondre en texte ; NativeOutput est refusé avec des outils (essais : README).
OUTPUT_SPEC = [AgentAnswer, str]

agent = Agent(
    output_type=OUTPUT_SPEC,
    deps_type=AgentDeps,
    retries=2,
    defer_model_check=True,
)


@agent.instructions
def _instructions(ctx: RunContext[AgentDeps]) -> str:
    schema = snapshot.describe_schema(ctx.deps.connection)
    return f"{RULES}\n\nSchéma de la base :\n{schema}\n\n{EXAMPLES}"


@agent.tool
def run_sql(ctx: RunContext[AgentDeps], sql: str) -> str:
    """Exécute UNE requête SELECT (ou WITH) en lecture seule sur la base ; 500 lignes au plus.

    Args:
        sql: la requête DuckDB à exécuter.
    """
    try:
        result = run_query(ctx.deps.connection, sql)
    except SqlRejected as error:
        ctx.deps.calls.append(ToolCall("run_sql", {"sql": sql}, f"refusée : {error}"))
        return f"ERREUR (requête refusée) : {error}"
    except duckdb.Error as error:
        message = str(error).splitlines()[0]
        ctx.deps.calls.append(ToolCall("run_sql", {"sql": sql}, f"erreur : {message}"))
        return f"ERREUR SQL : {message}. Corrige la requête (voir le schéma)."
    ctx.deps.results.append(result)
    ctx.deps.calls.append(
        ToolCall("run_sql", {"sql": result.sql}, f"ok : {len(result.rows)} ligne(s)")
    )
    return result.as_text()


@agent.tool
def make_chart(ctx: RunContext[AgentDeps], chart: ChartSpec) -> str:
    """Prépare un graphique Plotly à partir du DERNIER résultat de run_sql.

    Args:
        chart: type ('bar' ou 'line'), colonnes x et y, titre en français, couleur optionnelle.
    """
    last = ctx.deps.results[-1] if ctx.deps.results else None
    try:
        check_chart(chart, last)
    except SqlRejected as error:
        ctx.deps.calls.append(
            ToolCall("make_chart", chart.model_dump(), f"refusé : {error}")
        )
        return f"ERREUR : {error}"
    ctx.deps.chart = chart
    ctx.deps.calls.append(ToolCall("make_chart", chart.model_dump(), "ok"))
    return "Graphique prêt ; il sera affiché avec la réponse."


def ask(
    question: str,
    settings: LLMSettings | None = None,
    *,
    model=None,
    connection: duckdb.DuckDBPyConnection | None = None,
    request_limit: int = MAX_MODEL_REQUESTS,
) -> AnswerResult:
    """Pose une question à l'agent et renvoie la réponse avec sa trace complète.

    ``model`` remplace le modèle des réglages (modèles de test de PydanticAI).
    """
    settings = settings or (None if model is not None else settings_from_env())
    label = (
        settings.label if settings else getattr(model, "model_name", "modèle de test")
    )
    llm = model if model is not None else build_model(settings)
    own_connection = connection is None
    deps = AgentDeps(connection=connection or connect_readonly())
    prompt = question
    if settings and settings.model.startswith("qwen3"):
        prompt += " /no_think"  # Qwen3 : pas de longue réflexion (CPU sans GPU)
    try:
        for attempt in range(1 + MODEL_ERROR_RETRIES):
            try:
                run = agent.run_sync(
                    prompt,
                    model=llm,
                    deps=deps,
                    usage_limits=UsageLimits(request_limit=request_limit),
                )
                break
            except ModelHTTPError as error:
                # 400 « tool_use_failed » / « output_parse_failed » (Groq) : sortie mal
                # formée par le modèle ; une seule nouvelle tentative, à neuf.
                if not _is_malformed_output(error):
                    raise
                if attempt == MODEL_ERROR_RETRIES:
                    run = None
                    break
                deps = AgentDeps(connection=deps.connection)
        if run is None:  # deux sorties mal formées : réponse propre, pas d'erreur
            output, requests = AgentAnswer(answer=MALFORMED_ANSWER, has_data=False), 0
        else:
            output, requests = _as_answer(run.output, deps), run.usage.requests
    except UsageLimitExceeded:
        output = AgentAnswer(
            answer=(
                f"Je n'ai pas réussi à conclure en {request_limit} appels au modèle. "
                "Reformulez la question plus simplement."
            ),
            has_data=False,
        )
        requests = request_limit
    except ModelRateLimitError as error:
        raise RateLimitReached(_rate_limit_message(error)) from error
    except ModelHTTPError as error:
        if error.status_code == 429:
            raise RateLimitReached(_rate_limit_message(error)) from error
        code = _error_code(error)
        raise AgentError(
            f"Le modèle a renvoyé une erreur ({error.status_code}"
            + (f", {code}" if code else "")
            + ") ; reformulez la question ou réessayez."
        ) from error
    except (ModelAPIError, ConnectionError) as error:
        raise ModelUnavailable(_unavailable_message(settings)) from error
    except UnexpectedModelBehavior as error:
        output = AgentAnswer(
            answer=f"Le modèle n'a pas produit de réponse exploitable ({error}).",
            has_data=False,
        )
        requests = request_limit
    finally:
        if own_connection:
            deps.connection.close()
    return _result(question, output, deps, label, requests)


def _result(
    question: str, output: AgentAnswer, deps: AgentDeps, label: str, requests: int
) -> AnswerResult:
    last: QueryResult | None = deps.results[-1] if deps.results else None
    has_data = output.has_data and bool(last and last.rows)
    if not deps.results and _has_figures(output.answer):
        # Aucun montant ni pourcentage sans requête : une réponse chiffrée non
        # sourcée est écartée (les salutations, l'aide et les refus ne sont pas visés).
        output = AgentAnswer(answer=NO_DATA_ANSWER, has_data=False)
    figure = (
        build_figure(deps.chart, last) if deps.chart and last and has_data else None
    )
    sources = list(dict.fromkeys(s for r in deps.results for s in r.sources()))
    return AnswerResult(
        question=question,
        answer=output.answer if has_data or not output.has_data else NO_DATA_ANSWER,
        key_figure=output.key_figure if has_data else None,
        has_data=has_data,
        model_label=label,
        queries=[r.sql for r in deps.results],
        data=last.rows if last else [],
        chart=deps.chart if figure else None,
        figure=figure,
        sources=sources if has_data else [],
        calls=deps.calls,
        model_requests=requests,
    )


# Montant ou pourcentage : nombre à décimales, ou suivi d'une unité financière.
# « 15 sociétés », « de 2022 à 2025 » (aide, salutation, refus) ne sont pas visés.
FINANCIAL_FIGURE = re.compile(
    r"\d+[.,]\d+"
    r"|\d[\d\s\u202f\u00a0]*\s*(?:%|M\s?MAD|MAD|millions?|milliards?|Md\b|Mds\b|points?\b)",
    re.IGNORECASE,
)


def _has_figures(text: str) -> bool:
    """Vrai si le texte contient un montant ou un pourcentage (ex. « 366,85 M MAD »)."""
    return bool(FINANCIAL_FIGURE.search(text))


def _error_code(error: ModelHTTPError) -> str | None:
    """Code d'erreur du fournisseur (ex. « tool_use_failed »), s'il est fourni."""
    body = error.body if isinstance(error.body, dict) else {}
    detail = body.get("error", body)
    return detail.get("code") if isinstance(detail, dict) else None


def _is_malformed_output(error: ModelHTTPError) -> bool:
    """Erreur 400 due à une sortie mal formée par le modèle (outil ou réponse)."""
    if error.status_code != 400:
        return False
    code = _error_code(error)
    return code in MALFORMED_OUTPUT_CODES or any(
        known in str(error.body) for known in MALFORMED_OUTPUT_CODES
    )


def _as_answer(output: AgentAnswer | str, deps: AgentDeps) -> AgentAnswer:
    """Réponse texte libre ramenée à la forme structurée.

    Sans requête (salutation, aide, refus) : pas de donnée. Après une requête :
    la donnée existe si la dernière requête a renvoyé des lignes.
    """
    if isinstance(output, AgentAnswer):
        return output
    last = deps.results[-1] if deps.results else None
    return AgentAnswer(answer=str(output).strip(), has_data=bool(last and last.rows))


def _rate_limit_message(error: Exception | None = None) -> str:
    """Message de limite Groq : quota par minute ou quota quotidien."""
    detail = str(getattr(error, "body", "") or error or "").lower()
    if "per day" in detail:
        return (
            "Quota quotidien Groq atteint (offre gratuite : 100 requêtes par jour pour "
            "ce modèle et par compte Groq, reconstitué progressivement). Réessayez plus "
            "tard, ou passez sur le modèle local."
        )
    return (
        "Limite de requêtes Groq atteinte (offre gratuite : 10 requêtes par minute "
        "pour ce modèle et par compte Groq). Patientez une minute, ou passez sur le "
        "modèle local."
    )


def _unavailable_message(settings: LLMSettings | None) -> str:
    if settings and settings.provider == "ollama":
        return (
            f"Le modèle local ne répond pas ({settings.base_url}). Lancez Ollama et "
            f"téléchargez le modèle : `ollama pull {settings.model}`."
        )
    return "Le modèle en ligne est injoignable (connexion réseau ou clé Groq)."
