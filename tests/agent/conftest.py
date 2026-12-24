"""Fixtures de l'agent : réutilise le snapshot synthétique des tests de l'application."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from moroccan_markets_ai.analysis import snapshot

_spec = importlib.util.spec_from_file_location(
    "app_conftest", Path(__file__).parents[1] / "app" / "conftest.py"
)
_app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_app)

make_warehouse = _app.make_warehouse  # fixtures partagées, sans duplication
synthetic_snapshot = _app.synthetic_snapshot


@pytest.fixture
def agent_snapshot(request) -> Path:
    """Snapshot lu par les tests de l'agent : le vrai (versionné, lecture seule).

    Il ne demande pas scikit-learn, contrairement à la construction d'un snapshot
    synthétique, utilisée seulement en secours si le fichier versionné manque.
    """
    if snapshot.SNAPSHOT_PATH.is_file():
        return snapshot.SNAPSHOT_PATH
    return request.getfixturevalue("synthetic_snapshot")
