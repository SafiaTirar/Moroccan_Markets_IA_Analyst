"""Éléments communs aux pages : connexion au snapshot (en cache) et mise en forme."""

from __future__ import annotations

import html
import os
from pathlib import Path

import duckdb
import streamlit as st

from moroccan_markets_ai.analysis import snapshot


@st.cache_resource(show_spinner=False)
def _base_connection(path: str) -> duckdb.DuckDBPyConnection:
    """Une connexion en lecture seule par chemin de snapshot, gardée en cache."""
    return snapshot.connect(path)


def snapshot_path() -> str:
    """Chemin du snapshot : variable d'environnement SNAPSHOT_PATH, sinon data/snapshot.duckdb."""
    return os.environ.get("SNAPSHOT_PATH") or str(snapshot.SNAPSHOT_PATH)


def connection() -> duckdb.DuckDBPyConnection:
    """Un curseur par exécution de page : la connexion DuckDB n'est pas partagée entre fils."""
    try:
        return _base_connection(snapshot_path()).cursor()
    except FileNotFoundError as error:
        st.error(str(error))
        st.stop()


# Deux <div> qui se suivent : structure lue par tests/app/test_pages.py.
KPI_STYLE = (
    "<div class='mm-kpi-label'>{label}</div><div class='mm-kpi-value'>{value}</div>"
)

STYLE_PATH = Path(__file__).with_name("style.css")


def apply_style() -> None:
    """Charge app/style.css dans la page (thème de l'application)."""
    if STYLE_PATH.is_file():
        css = STYLE_PATH.read_text(encoding="utf-8")
        st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def hero(title: str, subtitle: str, badge: str) -> None:
    """Bandeau d'en-tête de l'application."""
    st.markdown(
        "<div class='mm-hero'>"
        f"<span class='mm-badge'>{html.escape(badge)}</span>"
        f"<h1>{html.escape(title)}</h1>"
        f"<p>{html.escape(subtitle)}</p>"
        "</div>",
        unsafe_allow_html=True,
    )


def kpi_card(column, label: str, value: str, caption: str | None = None) -> None:
    """Carte KPI : libellé, valeur, précision en petit dessous.

    Le texte passe à la ligne au lieu d'être coupé (contrairement à ``st.metric``,
    qui tronque la valeur avec « … » dans une colonne étroite).
    """
    with column, st.container(border=True):
        st.markdown(
            KPI_STYLE.format(label=html.escape(label), value=html.escape(value)),
            unsafe_allow_html=True,
        )
        if caption:
            st.caption(caption)
