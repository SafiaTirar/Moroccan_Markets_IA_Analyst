"""Page « Vue d'ensemble » : KPI, croissance par société, inflation, groupes."""

from __future__ import annotations

import streamlit as st
from common import connection, kpi_card

from moroccan_markets_ai.analysis import charts
from moroccan_markets_ai.app import queries

con = connection()

st.header("Vue d'ensemble")

kpis = queries.overview_kpis(con)
for column, kpi in zip(st.columns(4), kpis.values(), strict=True):
    kpi_card(column, kpi["label"], kpi["value"], kpi["caption"])

st.subheader("Croissance par société")
st.caption(
    "Le chiffre d'affaires par secteur dans le temps n'est pas présenté : trop peu de "
    "sociétés publient un chiffre d'affaires vérifié sur plusieurs années pour qu'une "
    "somme par secteur ait un sens. Le graphique montre à la place la dernière "
    "croissance annuelle disponible de chaque société."
)
choice = st.segmented_control(
    "Indicateur",
    options=list(queries.GROWTH_CHOICES),
    format_func=queries.GROWTH_CHOICES.get,
    default="NET_INCOME_GROWTH",
    key="growth_indicator",
)
choice = choice or "NET_INCOME_GROWTH"
growth = queries.latest_growth(con, choice)
if growth.empty:
    st.info(queries.NOT_AVAILABLE)
else:
    st.plotly_chart(
        charts.growth_by_company_chart(growth, queries.GROWTH_CHOICES[choice]),
        width="stretch",
    )
    for name in queries.rounded_to_million(con, choice):
        st.caption(
            f"{name.title() if name.isupper() else name} : valeurs publiées arrondies au "
            "million, la variation est un ordre de grandeur."
        )
    if (growth["numerator_indicator"] == "NET_INCOME_GROUP_SHARE").any():
        st.caption(
            "Résultat net : résultat total quand il est publié, sinon part du groupe "
            "(les deux années comparées utilisent toujours le même indicateur)."
        )

st.subheader("Inflation")
annual, monthly = queries.inflation_series(con)
st.plotly_chart(charts.inflation_chart(annual, monthly), width="stretch")

st.subheader("Sociétés et groupes")
st.caption(
    "Groupes k-means de structure du bilan (autonomie financière et taille du bilan). "
    "Seules les sociétés qui publient à la fois capitaux propres et total du bilan sont "
    "classées ; c'est une démonstration de la méthode sur peu de sociétés."
)
# st.table : le texte passe à la ligne, aucune colonne n'est coupée.
st.table(queries.companies_table(con), hide_index=True, border="horizontal")
