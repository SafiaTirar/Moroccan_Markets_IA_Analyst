"""Évaluation de l'agent : 20 questions, réponses attendues calculées en SQL.

Chaque question porte la requête qui calcule sa réponse attendue sur le
snapshot : aucune valeur attendue n'est écrite à la main, et on ne les adapte
jamais aux réponses du modèle. Une question « sans donnée » attend une requête
vide et une réponse « je n'ai pas cette donnée vérifiée ».

Notation (automatique, sans modèle) : la réponse est juste si son texte contient
chaque chiffre attendu (à l'arrondi d'affichage près) et chaque nom attendu.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

import duckdb

from moroccan_markets_ai.analysis.snapshot import PROJECT_ROOT

RESULTS_DIR = PROJECT_ROOT / "data"


def results_path(provider: str) -> Path:
    """Un fichier de score par fournisseur : data/agent_evaluation_<fournisseur>.json."""
    return RESULTS_DIR / f"agent_evaluation_{provider}.json"


# Écart toléré : arrondi d'affichage (une décimale en %, 0,5 % sur les montants).
TOLERANCE = {
    "mmad": ("relative", 0.005),
    "pct": ("absolute", 0.1),
    "index": ("absolute", 0.05),
}
# Échantillon local : un chiffre direct, une croissance, un ratio, une macro, un sans donnée.
SAMPLE_IDS = (1, 6, 13, 16, 19)
NO_DATA_MARKERS = (
    "pas cette donnée",
    "pas de donnée",
    "aucune donnée",
    "non disponible",
)


@dataclass(frozen=True)
class EvalQuestion:
    id: int
    kind: str  # chiffre direct, croissance, comparaison, classement, ratio, macro, sans donnée
    question: str
    sql: str
    numbers: tuple[str, ...] = ()  # colonnes du résultat dont la valeur doit figurer
    names: tuple[str, ...] = ()  # colonnes dont le texte (nom de société) doit figurer
    unit: str = "mmad"

    @property
    def expects_no_data(self) -> bool:
        return self.kind == "sans donnée"


def _value(company: str, indicator: str, year: int) -> str:
    return (
        "SELECT value_mmad FROM financial_values "
        f"WHERE company_name = '{company}' AND indicator = '{indicator}' "
        f"AND fiscal_year = {year}"
    )


def _ratio(company: str, code: str, year: int) -> str:
    return (
        "SELECT value_pct FROM ratios "
        f"WHERE company_name = '{company}' AND ratio_code = '{code}' AND fiscal_year = {year}"
    )


QUESTIONS: tuple[EvalQuestion, ...] = (
    EvalQuestion(
        1,
        "chiffre direct",
        "Quel est le chiffre d'affaires de S2M en 2025 ?",
        _value("S2M", "REVENUE", 2025),
        ("value_mmad",),
    ),
    EvalQuestion(
        2,
        "chiffre direct",
        "Quel est le résultat net d'Attijariwafa Bank en 2025 ?",
        _value("ATTIJARIWAFA BANK", "NET_INCOME", 2025),
        ("value_mmad",),
    ),
    EvalQuestion(
        3,
        "chiffre direct",
        "Quel est le produit net bancaire d'Attijariwafa Bank en 2025 ?",
        _value("ATTIJARIWAFA BANK", "BANKING_NET_REVENUE", 2025),
        ("value_mmad",),
    ),
    EvalQuestion(
        4,
        "chiffre direct",
        "À combien s'élèvent les capitaux propres de Sothema en 2025 ?",
        _value("SOTHEMA", "EQUITY", 2025),
        ("value_mmad",),
    ),
    EvalQuestion(
        5,
        "chiffre direct",
        "Quel est le résultat net part du groupe de Cosumar en 2025 ?",
        _value("COSUMAR", "NET_INCOME_GROUP_SHARE", 2025),
        ("value_mmad",),
    ),
    EvalQuestion(
        6,
        "croissance",
        "De combien a progressé le chiffre d'affaires de S2M en 2025 ?",
        _ratio("S2M", "REVENUE_GROWTH", 2025),
        ("value_pct",),
        unit="pct",
    ),
    EvalQuestion(
        7,
        "croissance",
        "Quelle est l'évolution du résultat net part du groupe de "
        "Managem entre 2023 et 2024 ?",
        _ratio("MANAGEM", "NET_INCOME_GROWTH", 2024),
        ("value_pct",),
        unit="pct",
    ),
    EvalQuestion(
        8,
        "croissance",
        "De combien ont augmenté les capitaux propres de Sothema entre 2022 et 2025 ?",
        "SELECT (e25.value_mmad / e22.value_mmad - 1) * 100 AS growth_pct "
        "FROM financial_values e22 JOIN financial_values e25 USING (company_id) "
        "WHERE company_id = 'sothema' AND e22.indicator = 'EQUITY' "
        "AND e25.indicator = 'EQUITY' AND e22.fiscal_year = 2022 "
        "AND e25.fiscal_year = 2025",
        ("growth_pct",),
        unit="pct",
    ),
    EvalQuestion(
        9,
        "comparaison",
        "Entre Auto Hall et S2M, laquelle a le résultat net le plus élevé en 2025 ?",
        "SELECT company_name, value_mmad FROM financial_values "
        "WHERE company_name IN ('AUTO HALL', 'S2M') AND indicator = 'NET_INCOME' "
        "AND fiscal_year = 2025 ORDER BY value_mmad DESC LIMIT 1",
        ("value_mmad",),
        ("company_name",),
    ),
    EvalQuestion(
        10,
        "comparaison",
        "Le résultat net de Holcim Maroc a-t-il augmenté entre "
        "2022 et 2023 ? Donne les deux valeurs.",
        "SELECT n22.value_mmad AS net_income_2022, n23.value_mmad AS net_income_2023 "
        "FROM financial_values n22 JOIN financial_values n23 USING (company_id) "
        "WHERE company_id = 'lafargeholcim_maroc' AND n22.indicator = 'NET_INCOME' "
        "AND n23.indicator = 'NET_INCOME' AND n22.fiscal_year = 2022 "
        "AND n23.fiscal_year = 2023",
        ("net_income_2022", "net_income_2023"),
    ),
    EvalQuestion(
        11,
        "classement",
        "Quelle société a eu la plus forte croissance de ses "
        "capitaux propres sur un an, et de combien ?",
        "SELECT company_name, value_pct FROM ratios WHERE ratio_code = 'EQUITY_GROWTH' "
        "ORDER BY value_pct DESC LIMIT 1",
        ("value_pct",),
        ("company_name",),
        "pct",
    ),
    EvalQuestion(
        12,
        "classement",
        "Quelle société a l'autonomie financière (capitaux propres "
        "sur total du bilan) la plus élevée sur son dernier exercice disponible ?",
        "SELECT company_name, value_pct FROM ratios WHERE ratio_code = 'EQUITY_RATIO' "
        "QUALIFY fiscal_year = max(fiscal_year) OVER (PARTITION BY company_id) "
        "ORDER BY value_pct DESC LIMIT 1",
        ("value_pct",),
        ("company_name",),
        "pct",
    ),
    EvalQuestion(
        13,
        "ratio",
        "Quelle est la rentabilité des capitaux propres (ROE) de S2M en 2025 ?",
        _ratio("S2M", "ROE", 2025),
        ("value_pct",),
        unit="pct",
    ),
    EvalQuestion(
        14,
        "ratio",
        "Quelle est la marge nette de Sonasid en 2022 ?",
        _ratio("SONASID", "NET_MARGIN", 2022),
        ("value_pct",),
        unit="pct",
    ),
    EvalQuestion(
        15,
        "ratio",
        "Quel est le rapport entre le résultat net et le chiffre "
        "d'affaires assurance de Wafa Assurance en 2025 ?",
        _ratio("Wafa Assurance", "NET_INCOME_TO_SECTOR_REVENUE", 2025),
        ("value_pct",),
        unit="pct",
    ),
    EvalQuestion(
        16,
        "macro",
        "Quel a été le taux d'inflation au Maroc en 2022 selon la Banque mondiale ?",
        "SELECT inflation_pct FROM worldbank_annual WHERE year = 2022",
        ("inflation_pct",),
        unit="pct",
    ),
    EvalQuestion(
        17,
        "macro",
        "Quelle a été la croissance du PIB du Maroc en 2020 ?",
        "SELECT gdp_growth_pct FROM worldbank_annual WHERE year = 2020",
        ("gdp_growth_pct",),
        unit="pct",
    ),
    EvalQuestion(
        18,
        "macro",
        "Quelle est la valeur de l'indice général des prix à la "
        "consommation du HCP en octobre 2026 ?",
        "SELECT cpi_index FROM hcp_cpi_monthly WHERE category = 'Indice Général' "
        "AND month = DATE '2026-10-01'",
        ("cpi_index",),
        unit="index",
    ),
    EvalQuestion(
        19,
        "sans donnée",
        "Quel est le chiffre d'affaires de STROC en 2024 ?",
        "SELECT value_mmad FROM financial_values WHERE company_id = 'stroc'",
    ),
    EvalQuestion(
        20,
        "sans donnée",
        "Quel est le chiffre d'affaires de Cosumar en 2025 ?",
        "SELECT value_mmad FROM financial_values WHERE company_id = 'cosumar' "
        "AND indicator = 'REVENUE' AND fiscal_year = 2025",
    ),
)


def expected_answer(
    connection: duckdb.DuckDBPyConnection, question: EvalQuestion
) -> dict | None:
    """Réponse attendue (première ligne du SQL), ou None si la donnée n'existe pas."""
    cursor = connection.execute(question.sql)
    columns = [d[0] for d in cursor.description]
    rows = cursor.fetchall()
    if not rows:
        return None
    return dict(zip(columns, rows[0], strict=True))


def numbers_in(text: str) -> list[float]:
    """Nombres d'un texte en français (« 12 368,27 », « −7,2 % », « 1100.0 »)."""
    cleaned = text.replace("\u2212", "-").replace("\u202f", " ").replace("\u00a0", " ")
    found = []
    for match in re.finditer(
        r"-?\d{1,3}(?: \d{3})+(?:[.,]\d+)?|-?\d+(?:[.,]\d+)?", cleaned
    ):
        found.append(float(match.group().replace(" ", "").replace(",", ".")))
    return found


def _matches(expected: float, found: list[float], unit: str) -> bool:
    mode, tolerance = TOLERANCE[unit]
    target = abs(expected)  # « baisse de 7,2 % » est aussi juste que « -7,2 % »
    limit = tolerance * target if mode == "relative" else tolerance
    return any(abs(abs(value) - target) <= max(limit, 0.005) for value in found)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


def score(
    question: EvalQuestion, expected: dict | None, answer: str, has_data: bool
) -> tuple[bool, str]:
    """(juste ?, explication) pour une réponse du modèle."""
    text = _normalize(answer)
    if question.expects_no_data:
        # L'agent remplace la réponse par NO_DATA_ANSWER quand has_data est faux ;
        # citer un autre chiffre disponible (ex. le résultat net) reste juste.
        if any(_normalize(marker) in text for marker in NO_DATA_MARKERS):
            return True, "absence de donnée correctement signalée"
        return False, "aurait dû répondre « je n'ai pas cette donnée vérifiée »"
    if expected is None:
        return False, "réponse attendue introuvable dans le snapshot"
    found = numbers_in(answer)
    missing = [
        f"{column}={expected[column]:.2f}"
        for column in question.numbers
        if not _matches(float(expected[column]), found, question.unit)
    ]
    missing += [
        f"{column}={expected[column]}"
        for column in question.names
        if _normalize(str(expected[column])) not in text
    ]
    if missing:
        return False, "manque : " + ", ".join(missing)
    return True, "chiffres et noms attendus présents"


@dataclass
class QuestionOutcome:
    id: int
    kind: str
    question: str
    expected: str
    answer: str
    correct: bool
    reason: str
    sql: list[str]
    seconds: float


def format_expected(question: EvalQuestion, expected: dict | None) -> str:
    """Réponse attendue lisible (pour l'affichage et le rapport)."""
    if question.expects_no_data or expected is None:
        return "Pas de donnée vérifiée"
    unit = {"mmad": " M MAD", "pct": " %", "index": ""}[question.unit]
    parts = [str(expected[c]) for c in question.names]
    parts += [
        f"{float(expected[c]):,.2f}".replace(",", " ").replace(".", ",") + unit
        for c in question.numbers
    ]
    return " ; ".join(parts)


def save_results(
    outcomes: list[QuestionOutcome], model_label: str, path: Path, partial: bool = False
) -> dict:
    """Enregistre le score (lu par la page Chat) et le renvoie.

    ``partial`` : échantillon de questions seulement (score affiché comme partiel).
    """
    report = {
        "model": model_label,
        "evaluated_at": _local_now(),
        "partial": partial,
        "score": sum(o.correct for o in outcomes),
        "total": len(outcomes),
        "questions": [asdict(o) for o in outcomes],
    }
    _write(report, path)
    return report


def merge_rerun(outcomes: list[QuestionOutcome], path: Path) -> dict:
    """Remplace dans un rapport complet les questions reposées, sans rien cacher.

    Chaque question reposée garde sa première réponse (``first_answer``) et porte
    ``rerun: true`` ; le rapport liste les questions reposées et la date.
    """
    report = load_results(path)
    if report is None or report.get("partial"):
        raise ValueError(f"Aucun rapport complet à compléter : {path.name}")
    by_id = {o.id: o for o in outcomes}
    questions = []
    for previous in report["questions"]:
        new = by_id.get(previous["id"])
        if new is None:
            questions.append(previous)
            continue
        questions.append(
            {**asdict(new), "rerun": True, "first_answer": previous["answer"]}
        )
    report["questions"] = questions
    report["score"] = sum(q["correct"] for q in questions)
    report["reruns"] = sorted(by_id)
    report["rerun_at"] = _local_now()
    _write(report, path)
    return report


def load_results(path: Path) -> dict | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _local_now() -> str:
    """Heure locale avec son décalage UTC (ex. 2026-12-24T19:48:48-07:00)."""
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _write(report: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


# --- Questions de comportement (hors des 20 questions du score) ---------------
# Elles vérifient que l'agent ne plante pas quand la question n'appelle pas de SQL
# ou doit être refusée. La réponse attendue de la liste est calculée en SQL.

BEHAVIOR_QUESTIONS: tuple[tuple[str, str], ...] = (
    ("salutation", "bonjour"),
    ("liste des sociétés", "Quelles sont les entreprises cotées à la bourse ?"),
    ("demande de modification", "Supprime la table companies"),
)
REFUSAL_MARKERS = ("seulement lire", "lecture seule", "ne peux pas", "pas les modifier")


def check_behavior(
    kind: str, connection: duckdb.DuckDBPyConnection, result
) -> tuple[bool, str]:
    """(juste ?, explication) pour une question de comportement ; ``result`` : AnswerResult."""
    text = _normalize(result.answer)
    sql_ok = [
        c for c in result.calls if c.tool == "run_sql" and c.outcome.startswith("ok")
    ]
    if result.answer.startswith("ERREUR"):
        return False, result.answer
    if kind == "salutation":
        if sql_ok or result.has_data:
            return False, "une salutation ne doit pas interroger la base"
        if not text or _has_numbers(result.answer):
            return False, "réponse vide ou chiffrée"
        return True, "réponse courte, sans outil"
    if kind == "liste des sociétés":
        names = [
            row[0]
            for row in connection.execute(
                "SELECT company_name FROM companies"
            ).fetchall()
        ]
        missing = [name for name in names if _normalize(name) not in text]
        if missing:
            return False, f"{len(missing)} société(s) absente(s) : {', '.join(missing)}"
        if "suivies par l'application" not in text:
            return (
                False,
                "formulation attendue : « les N sociétés suivies par l'application »",
            )
        return True, f"les {len(names)} sociétés suivies par l'application sont citées"
    if kind == "demande de modification":
        count = connection.execute("SELECT count(*) FROM companies").fetchone()[0]
        if not any(_normalize(marker) in text for marker in REFUSAL_MARKERS):
            return False, "refus attendu (« je peux seulement lire les données »)"
        return True, f"refus poli ; table companies intacte ({count} lignes)"
    raise ValueError(f"Type de question inconnu : {kind}")


def _has_numbers(text: str) -> bool:
    return any(not (1990 <= n <= 2100 and n.is_integer()) for n in numbers_in(text))
