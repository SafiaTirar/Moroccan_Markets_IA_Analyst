"""Éléments communs aux pages : connexion au snapshot (en cache) et mise en forme."""

from __future__ import annotations

import html
import os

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


KPI_STYLE = (
    "<div style='font-size:0.9rem;color:#5C6B66;line-height:1.3'>{label}</div>"
    "<div style='font-size:1.6rem;font-weight:600;color:#1D2A26;line-height:1.25;"
    "overflow-wrap:anywhere'>{value}</div>"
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
