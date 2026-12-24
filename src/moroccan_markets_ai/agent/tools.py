"""Les deux outils de l'agent : ``run_sql`` (lecture seule) et ``make_chart``.

Garde-fous de ``run_sql`` :

* une seule instruction, de type ``SELECT`` (une requête ``WITH`` en est une) ;
* connexion DuckDB en lecture seule, sans accès aux fichiers ni au réseau
  (``enable_external_access = false``, configuration verrouillée) ;
* au plus ``MAX_ROWS`` lignes renvoyées ;
* toute erreur est renvoyée au modèle sous forme de message, jamais levée.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Literal

import duckdb
import plotly.graph_objects as go
from pydantic import BaseModel, Field

from moroccan_markets_ai.analysis import charts, snapshot

MAX_ROWS = 500
MACRO_SOURCES = {
    "worldbank_annual": "Banque mondiale : indicateurs annuels du Maroc",
    "hcp_cpi_monthly": "HCP : indice des prix à la consommation (base 100 = 2017)",
}


class SqlRejected(ValueError):
    """Requête refusée par les garde-fous (message en français)."""


def connect_readonly(path: Path | str | None = None) -> duckdb.DuckDBPyConnection:
    """Connexion de l'agent : celle du snapshot (lecture seule, sans accès aux fichiers
    ni au réseau, configuration verrouillée). Chemin : argument, SNAPSHOT_PATH ou défaut.
    """
    return snapshot.connect(path)


def validate_sql(connection: duckdb.DuckDBPyConnection, sql: str) -> str:
    """Renvoie la requête nettoyée, ou lève ``SqlRejected``."""
    query = (sql or "").strip().rstrip(";").strip()
    if not query:
        raise SqlRejected("Requête vide.")
    try:
        statements = connection.extract_statements(query)
    except duckdb.Error as error:
        raise SqlRejected(f"Requête illisible : {error}") from error
    if len(statements) != 1:
        raise SqlRejected(
            f"Une seule instruction est autorisée ({len(statements)} reçues)."
        )
    if statements[0].type != duckdb.StatementType.SELECT:
        raise SqlRejected(
            "Seules les requêtes SELECT ou WITH sont autorisées "
            f"(reçu : {statements[0].type.name})."
        )
    return query


@dataclass
class QueryResult:
    sql: str
    columns: list[str]
    rows: list[dict[str, object]]
    truncated: bool

    def sources(self) -> list[str]:
        """Sources lisibles des lignes : « PDF, p. N » et sources macroéconomiques."""
        found: list[str] = []
        for row in self.rows:
            if row.get("pdf_file") and row.get("page") is not None:
                found.append(f"{row['pdf_file']}, p. {row['page']}")
            for column in ("numerator_source", "denominator_source"):
                if row.get(column):
                    found.append(str(row[column]).replace(" p. ", ", p. "))
        lowered = self.sql.lower()
        found += [label for table, label in MACRO_SOURCES.items() if table in lowered]
        return list(dict.fromkeys(found))

    def as_text(self, limit: int = 60) -> str:
        """Résultat compact pour le modèle (lignes au format « col=val | … »)."""
        if not self.rows:
            return "0 ligne : aucune donnée ne correspond à cette requête."
        lines = [
            f"{len(self.rows)} ligne(s)"
            + (" (tronqué à 500)" if self.truncated else "")
        ]
        for row in self.rows[:limit]:
            lines.append(" | ".join(f"{k}={_text(v)}" for k, v in row.items()))
        if len(self.rows) > limit:
            lines.append(f"… {len(self.rows) - limit} ligne(s) de plus non affichées")
        return "\n".join(lines)


def run_query(connection: duckdb.DuckDBPyConnection, sql: str) -> QueryResult:
    """Exécute une requête validée ; au plus ``MAX_ROWS`` lignes."""
    query = validate_sql(connection, sql)
    cursor = connection.execute(query)
    columns = [d[0] for d in cursor.description]
    raw = cursor.fetchmany(MAX_ROWS + 1)
    rows = [
        {column: _clean(value) for column, value in zip(columns, row, strict=True)}
        for row in raw[:MAX_ROWS]
    ]
    return QueryResult(
        sql=query, columns=columns, rows=rows, truncated=len(raw) > MAX_ROWS
    )


class ChartSpec(BaseModel):
    """Graphique demandé par l'agent, construit sur le dernier résultat SQL."""

    kind: Literal["bar", "line"] = Field(
        description="'bar' (barres) ou 'line' (courbe)"
    )
    x: str = Field(description="Colonne du résultat SQL en abscisse (ex. fiscal_year)")
    y: str = Field(description="Colonne numérique en ordonnée (ex. value_mmad)")
    title: str = Field(description="Titre du graphique, en français")
    color: str | None = Field(
        default=None,
        description="Colonne optionnelle qui sépare les séries (ex. company_name)",
    )


def check_chart(spec: ChartSpec, result: QueryResult | None) -> None:
    """Lève ``SqlRejected`` si le graphique ne correspond pas au résultat."""
    if result is None or not result.rows:
        raise SqlRejected("Aucun résultat SQL à représenter : appelez d'abord run_sql.")
    for column in (spec.x, spec.y, spec.color):
        if column and column not in result.columns:
            raise SqlRejected(
                f"Colonne inconnue : {column}. Colonnes disponibles : {', '.join(result.columns)}."
            )
    if not any(isinstance(row[spec.y], (int, float)) for row in result.rows):
        raise SqlRejected(f"La colonne {spec.y} ne contient aucun nombre.")


def build_figure(spec: ChartSpec, result: QueryResult) -> go.Figure:
    """Figure Plotly au style commun de l'application."""
    groups: dict[str, list[dict]] = {}
    for row in result.rows:
        key = str(row[spec.color]) if spec.color else spec.y
        groups.setdefault(key, []).append(row)
    palette = [charts.GREEN, charts.GOLD, charts.RED, charts.GREY, charts.GREEN_LIGHT]
    figure = go.Figure()
    for index, (name, rows) in enumerate(groups.items()):
        x = [str(row[spec.x]) for row in rows]
        y = [row[spec.y] for row in rows]
        color = palette[index % len(palette)]
        if spec.kind == "bar":
            figure.add_trace(go.Bar(x=x, y=y, name=name, marker_color=color))
        else:
            figure.add_trace(
                go.Scatter(
                    x=x, y=y, name=name, mode="lines+markers", line={"color": color}
                )
            )
    figure.update_xaxes(type="category")
    charts.apply_style(figure, spec.title)
    figure.update_layout(height=400, showlegend=bool(spec.color), barmode="group")
    return figure


@dataclass
class ToolCall:
    tool: str
    arguments: dict[str, object]
    outcome: str  # « ok : 3 lignes », « refusée : … »


@dataclass
class AgentDeps:
    """État d'une question : connexion, résultats, graphique, trace des outils."""

    connection: duckdb.DuckDBPyConnection
    results: list[QueryResult] = field(default_factory=list)
    chart: ChartSpec | None = None
    calls: list[ToolCall] = field(default_factory=list)


def _clean(value: object) -> object:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return value


def _text(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, float):
        return (
            re.sub(r"\.?0+$", "", f"{value:.4f}")
            if abs(value) < 1e6
            else f"{value:.0f}"
        )
    return str(value)
