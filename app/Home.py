"""Point d'entrée de l'application : uv run streamlit run app/Home.py"""

from __future__ import annotations

import sys
from pathlib import Path

# Le code est dans src/ : on l'ajoute au chemin pour que l'application tourne sans
# installer le projet (Streamlit Cloud lance « streamlit run app/Home.py »).
SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import streamlit as st

st.set_page_config(
    page_title="Moroccan Markets AI Analyst",
    page_icon="📊",
    layout="wide",
)

from common import apply_style, hero

apply_style()

pages = st.navigation(
    [
        st.Page(
            "views/overview.py",
            title="Vue d'ensemble",
            icon=":material/insights:",
            default=True,
        ),
        st.Page(
            "views/company.py",
            title="Société",
            icon=":material/apartment:",
            url_path="societe",
        ),
        st.Page(
            "views/chat.py", title="Chat", icon=":material/forum:", url_path="chat"
        ),
    ]
)

hero(
    "Moroccan Markets AI Analyst",
    "Sociétés cotées à la Bourse de Casablanca. Sources : rapports annuels publiés par "
    "l'AMMC (chiffres vérifiés), Haut-Commissariat au Plan (indice des prix), "
    "Banque mondiale (inflation, croissance du PIB).",
    "Données vérifiées · Bourse de Casablanca",
)

pages.run()
