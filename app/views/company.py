"""Page « Société » : chiffres d'une société, son groupe et la source de chaque chiffre."""

from __future__ import annotations

import streamlit as st
from common import connection, kpi_card

from moroccan_markets_ai.analysis import charts
from moroccan_markets_ai.app import queries

con = connection()

st.header("Société")

options = queries.company_options(con)
names = dict(zip(options["company_id"], options["company_name"], strict=True))
company_id = st.selectbox(
    "Choisir une société",
    options=list(names),
    format_func=names.get,
    key="company",
)
company = options.set_index("company_id").loc[company_id]
st.caption(f"Secteur : {company['sector']}")

if not company["has_verified_data"]:
    st.info(
        "Aucune donnée vérifiée pour cette société dans les rapports analysés : "
        "aucun chiffre n'est affiché plutôt qu'une valeur estimée."
    )
    st.stop()

values = queries.company_values(con, company_id)
ratio_frame = queries.company_ratios(con, company_id)

cards = queries.latest_cards(values, ratio_frame, company["sector"])
st.subheader("Derniers chiffres disponibles")
st.caption(
    "Pour chaque indicateur : sa dernière valeur vérifiée, avec son exercice entre parenthèses."
)
for column, card in zip(st.columns(len(cards)), cards, strict=True):
    kpi_card(column, card["label"], card["value"])

group = company["cluster_name"]
short, detail = queries.split_cluster_name(group)
st.markdown(
    "**Groupe (structure du bilan) :** "
    + (f"{short} ({detail})" if short and detail else short or queries.NOT_CLASSIFIED)
)

revenue, revenue_code = queries.revenue_series(values, company["sector"])
net_income, net_code = queries.net_income_series(values)
left, right = st.columns(2)
with left:
    if revenue.empty and net_income.empty:
        st.info("Revenus et résultat net : " + queries.NOT_AVAILABLE.lower() + ".")
    else:
        st.plotly_chart(
            charts.company_history_chart(
                revenue,
                revenue["indicator_label"].iloc[0] if revenue_code else "Revenus",
                net_income,
                net_income["indicator_label"].iloc[0] if net_code else "Résultat net",
            ),
            width="stretch",
        )
with right:
    margin, margin_code = queries.margin_series(ratio_frame, company["sector"])
    if margin_code is None:
        st.info(
            "Marge : " + queries.NOT_AVAILABLE.lower() + " (il faut le résultat net et "
            "les revenus de la même année)."
        )
    else:
        label = margin["ratio_label"].iloc[0]
        st.plotly_chart(charts.margin_chart(margin, label), width="stretch")
        if margin_code == "NET_INCOME_TO_SECTOR_REVENUE":
            st.caption(
                "Banques, assurances, foncières : le résultat est rapporté aux revenus du "
                "secteur ; ce ratio ne se compare pas à la marge nette d'un industriel."
            )

st.subheader("D'où viennent les chiffres")
st.caption(
    "Chaque valeur est tirée d'un rapport annuel publié par l'AMMC (nom du PDF, page)."
)
# st.table : le texte passe à la ligne, aucune colonne n'est coupée.
st.table(queries.sources_table(values), hide_index=True, border="horizontal")
