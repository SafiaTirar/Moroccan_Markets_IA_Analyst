"""Évalue l'agent sur les 20 questions et enregistre le score x/20.

Usage :
    uv run python scripts/evaluate_agent.py               # fournisseur de LLM_PROVIDER
    uv run python scripts/evaluate_agent.py --provider groq --pause 20
    uv run python scripts/evaluate_agent.py --provider ollama --sample   # 5 questions
    uv run python scripts/evaluate_agent.py --provider groq --rerun 2 12

Le score est écrit dans data/agent_evaluation_<fournisseur>.json (affiché par la page Chat).
En cas d'erreur 429 (limite Groq), pause puis nouvel essai : la question n'est pas comptée fausse.
"""

from __future__ import annotations

import argparse
import sys
import time

from dotenv import load_dotenv

from moroccan_markets_ai.agent.agent import (
    AgentError,
    ModelUnavailable,
    RateLimitReached,
    ask,
)
from moroccan_markets_ai.agent.config import settings_from_env
from moroccan_markets_ai.agent.evaluation import (
    BEHAVIOR_QUESTIONS,
    QUESTIONS,
    SAMPLE_IDS,
    QuestionOutcome,
    check_behavior,
    expected_answer,
    format_expected,
    merge_rerun,
    results_path,
    save_results,
    score,
)
from moroccan_markets_ai.agent.tools import connect_readonly
from moroccan_markets_ai.analysis.snapshot import PROJECT_ROOT


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider", choices=["ollama", "groq"], default=None)
    parser.add_argument(
        "--pause",
        type=float,
        default=0.0,
        help="secondes entre deux questions (limite Groq gratuite)",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--only", type=int, nargs="*", help="questions à poser, sans enregistrer"
    )
    group.add_argument(
        "--sample",
        action="store_true",
        help=f"échantillon {list(SAMPLE_IDS)}, enregistré comme score partiel",
    )
    group.add_argument(
        "--behavior",
        action="store_true",
        help="questions de comportement (salutation, liste, refus), hors score",
    )
    group.add_argument(
        "--rerun",
        type=int,
        nargs="+",
        help="reposer ces questions et les remplacer dans le rapport complet",
    )
    parser.add_argument(
        "--no-save", action="store_true", help="ne pas enregistrer le score"
    )
    parser.add_argument(
        "--retry-wait",
        type=float,
        default=65.0,
        help="secondes d'attente après une erreur 429 avant de reposer la question",
    )
    parser.add_argument(
        "--retries", type=int, default=5, help="nouveaux essais après une erreur 429"
    )
    args = parser.parse_args()

    load_dotenv(PROJECT_ROOT / ".env")
    settings = settings_from_env(provider=args.provider)
    connection = connect_readonly()
    if args.behavior:
        return run_behavior(settings, connection, args)
    selected = args.only or args.rerun or (list(SAMPLE_IDS) if args.sample else None)
    questions = [q for q in QUESTIONS if not selected or q.id in selected]
    print(f"Modèle : {settings.label} — {len(questions)} question(s)\n")
    outcomes = []
    for question in questions:
        expected = expected_answer(connection, question)
        start = time.perf_counter()
        for attempt in range(args.retries + 1):
            try:
                result = ask(question.question, settings, connection=connection)
                answer, has_data, sql = result.answer, result.has_data, result.queries
                break
            except RateLimitReached as error:
                if "quotidien" in str(error):
                    raise SystemExit(f"{error} Évaluation interrompue.") from None
                # Limite de débit : ce n'est pas une erreur du modèle, on attend et on
                # repose la question (elle n'est pas comptée fausse pour autant).
                if attempt == args.retries:
                    raise SystemExit(
                        f"Limite 429 persistante à la question {question.id} : "
                        "évaluation interrompue, relancer plus tard."
                    ) from None
                print(
                    f"       (429 : pause de {args.retry_wait:.0f} s puis nouvel essai)"
                )
                time.sleep(args.retry_wait)
                start = time.perf_counter()
            except ModelUnavailable as error:
                # Panne de connexion : aucune réponse du modèle, donc pas de score.
                raise SystemExit(
                    f"Question {question.id} : {error} Évaluation interrompue, "
                    "aucun score enregistré."
                ) from None
            except AgentError as error:
                answer, has_data, sql = f"ERREUR : {error}", False, []
                break
        seconds = time.perf_counter() - start
        correct, reason = score(question, expected, answer, has_data)
        if answer.startswith("ERREUR"):
            correct, reason = False, answer
        outcomes.append(
            QuestionOutcome(
                question.id,
                question.kind,
                question.question,
                format_expected(question, expected),
                answer,
                correct,
                reason,
                sql,
                round(seconds, 1),
            )
        )
        mark = "OK " if correct else "NON"
        print(f"[{mark}] {question.id:>2}. {question.question}")
        print(f"       attendu : {format_expected(question, expected)}")
        print(f"       réponse : {answer}  ({seconds:.0f} s ; {reason})\n")
        if args.pause:
            time.sleep(args.pause)
    total = sum(o.correct for o in outcomes)
    print(f"Score : {total} / {len(outcomes)}")
    path = results_path(settings.provider)
    if args.no_save or args.only:
        return 0
    if args.rerun:
        report = merge_rerun(outcomes, path)
        print(f"Score du rapport complet : {report['score']} / {report['total']}")
    else:
        save_results(outcomes, settings.label, path, partial=args.sample)
    print(f"Enregistré dans data/{path.name}")
    return 0


def run_behavior(settings, connection, args) -> int:
    """Pose les questions de comportement ; résultat affiché, jamais compté au score."""
    print(f"Modèle : {settings.label} — questions de comportement (hors score)\n")
    passed = 0
    for kind, question in BEHAVIOR_QUESTIONS:
        result = None
        for attempt in range(args.retries + 1):
            try:
                result = ask(question, settings, connection=connection)
                break
            except RateLimitReached as error:
                if "quotidien" in str(error) or attempt == args.retries:
                    raise SystemExit(f"{error} Questions interrompues.") from None
                print(
                    f"       (429 : pause de {args.retry_wait:.0f} s puis nouvel essai)"
                )
                time.sleep(args.retry_wait)
            except AgentError as error:
                print(f"[NON] {kind} : {question}\n       ERREUR : {error}\n")
                break
        if result is not None:
            ok, reason = check_behavior(kind, connection, result)
            passed += ok
            tools = (
                ", ".join(f"{c.tool} ({c.outcome})" for c in result.calls) or "aucun"
            )
            print(f"[{'OK ' if ok else 'NON'}] {kind} : {question}")
            print(f"       outils : {tools}")
            print(f"       réponse : {result.answer}\n       ({reason})\n")
        if args.pause:
            time.sleep(args.pause)
    print(f"Comportement : {passed} / {len(BEHAVIOR_QUESTIONS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
