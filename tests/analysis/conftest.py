"""Entrepôts DuckDB de test, construits avec le vrai schéma de l'entrepôt."""

from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path

import duckdb
import pytest

from moroccan_markets_ai.data.warehouse.loader import SCHEMA_FILE

COMPANIES = [
    ("alpha", "ALPHA", "Industrie"),
    ("beta", "BETA", "Banques"),
    ("gamma", "GAMMA", "Industrie"),
]

# (société, exercice du rapport, année observée, indicateur, valeur en MAD, périmètre)
Observation = tuple[str, int, int, str, str, str]

DEFAULT_OBSERVATIONS: list[Observation] = [
    ("alpha", 2024, 2024, "REVENUE", "1000000", "CONSOLIDATED"),
    ("alpha", 2025, 2024, "REVENUE", "1000500", "CONSOLIDATED"),
    ("alpha", 2025, 2025, "REVENUE", "1200000", "CONSOLIDATED"),
    ("alpha", 2025, 2025, "NET_INCOME", "120000", "CONSOLIDATED"),
    ("beta", 2025, 2025, "NET_INCOME", "-5000", "SOCIAL"),
]


def build_warehouse(path: Path, observations: list[Observation]) -> Path:
    connection = duckdb.connect(str(path))
    try:
        connection.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        for company in COMPANIES:
            connection.execute(
                "INSERT INTO dim_company VALUES (?, ?, ?, '[]')", list(company)
            )
        counter = itertools.count(1)
        for company, report_year, year, indicator, value, perimeter in observations:
            connection.execute(
                "INSERT INTO fact_financial_observations VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, 'MAD', 1, ?, ?, ?, 'T1', 'VERIFIED')",
                [
                    f"ref-{next(counter)}",
                    company,
                    report_year,
                    str(year),
                    year,
                    year != report_year,
                    indicator,
                    value,
                    perimeter,
                    "a" * 64,
                    7,
                ],
            )
        connection.executemany(
            "INSERT INTO fact_hcp_monthly VALUES "
            "(?, 'consumer_price_index', ?, ?, 'index_points', 2017, 'u', 'f', ?, 's', 1)",
            [
                ["2024-12-01", "Indice Général", "118.0", "b" * 64],
                ["2025-12-01", "Indice Général", "119.0", "b" * 64],
                ["2025-12-01", "Alimentation", "130.0", "b" * 64],
            ],
        )
        connection.executemany(
            "INSERT INTO fact_worldbank_annual VALUES "
            "('MAR', ?, ?, ?, 'percent', 'u', 'f', ?)",
            [
                [2025, "gdp_growth_annual_pct", "4.5", "c" * 64],
                [2025, "inflation_consumer_prices_annual_pct", "0.7", "c" * 64],
            ],
        )
    finally:
        connection.close()
    return path


@pytest.fixture
def make_warehouse(tmp_path: Path) -> Callable[[list[Observation] | None], Path]:
    def factory(observations: list[Observation] | None = None) -> Path:
        return build_warehouse(
            tmp_path / "warehouse.duckdb",
            DEFAULT_OBSERVATIONS if observations is None else observations,
        )

    return factory
