"""Snapshots de test pour l'application (réutilise la fixture ``make_warehouse``)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from moroccan_markets_ai.analysis import snapshot

_spec = importlib.util.spec_from_file_location(
    "analysis_conftest", Path(__file__).parents[1] / "analysis" / "conftest.py"
)
_analysis = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_analysis)
make_warehouse = _analysis.make_warehouse  # fixture partagée, sans duplication

C = "CONSOLIDATED"
# alpha (Industrie) : deux années ; beta (Banques) : PNB ; gamma : aucune donnée.
OBSERVATIONS = [
    ("alpha", 2025, 2024, "REVENUE", "1000000000", C),
    ("alpha", 2025, 2025, "REVENUE", "1200000000", C),
    ("alpha", 2025, 2024, "NET_INCOME", "100000000", C),
    ("alpha", 2025, 2025, "NET_INCOME", "90000000", C),
    ("alpha", 2025, 2024, "EQUITY", "500000000", C),
    ("alpha", 2025, 2024, "TOTAL_ASSETS", "1000000000", C),
    ("beta", 2025, 2025, "BANKING_NET_REVENUE", "400000000", C),
    ("beta", 2025, 2025, "NET_INCOME", "100000000", C),
]

REAL_SNAPSHOT = snapshot.SNAPSHOT_PATH
requires_real_snapshot = pytest.mark.skipif(
    not REAL_SNAPSHOT.is_file(),
    reason="Snapshot absent : lancer scripts/export_snapshot.py",
)


@pytest.fixture
def synthetic_snapshot(make_warehouse, tmp_path) -> Path:
    # Construire un snapshot passe par le clustering (scikit-learn), dépendance de
    # l'export seulement : absente de requirements.txt (application déployée).
    pytest.importorskip(
        "sklearn", reason="construction du snapshot : scikit-learn requis"
    )
    sources = tmp_path / "sources.json"
    sources.write_text(
        json.dumps(
            {"reports": [{"pdf_sha256": "a" * 64, "pdf_file": "Test_RFA_2025.pdf"}]}
        ),
        encoding="utf-8",
    )
    target = tmp_path / "snapshot.duckdb"
    snapshot.export_snapshot(make_warehouse(OBSERVATIONS), target, sources, None)
    return target
