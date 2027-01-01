"""Graphiques Plotly de l'analyse, avec un style commun (notebook et Streamlit)."""

from __future__ import annotations

from itertools import combinations, product
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from moroccan_markets_ai.analysis.dataset import INDICATOR_LABELS
from moroccan_markets_ai.analysis.findings import MILLION, Finding

if TYPE_CHECKING:  # scikit-learn n'est chargé que pour le graphique des groupes
    from moroccan_markets_ai.analysis.clustering import ClusteringResult, Features

GREEN = "#0B4F3C"
GREEN_LIGHT = "#1F7A5C"
GOLD = "#D79A2B"
RED = "#B5322E"
GREY = "#5C6B66"
INK = "#1D2A26"
GRID = "#E3E9E6"

FONT = {
    "family": "Plus Jakarta Sans, Inter, Segoe UI, Calibri, Arial, sans-serif",
    "size": 13,
    "color": INK,
}


def apply_style(
    figure: go.Figure, title: str, subtitle: str | None = None
) -> go.Figure:
    """Titre, police, fond blanc et grille discrète, identiques sur tous les graphiques."""
    text = f"<b>{title}</b>"
    if subtitle:
        text += (
            f"<br><span style='font-size:12.5px;color:{GREY};font-weight:400'>"
            f"{subtitle}</span>"
        )
    figure.update_layout(
        title={"text": text, "x": 0, "xanchor": "left", "font": {"size": 17}},
        font=FONT,
        colorway=[GREEN, GOLD, GREEN_LIGHT, "#3C6FB0", RED, GREY],
        barcornerradius=6,  # barres aux coins arrondis
        hoverlabel={
            "bgcolor": INK,
            "bordercolor": INK,
            "font": {"family": FONT["family"], "color": "white", "size": 13},
        },
        legend={"orientation": "h", "y": -0.18, "x": 0, "font": {"size": 12}},
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",  # la carte CSS donne le fond
        separators=", ",  # virgule décimale, espace des milliers (usage français)
        margin={"l": 24, "r": 24, "t": 90, "b": 50},
    )
    figure.update_xaxes(showgrid=False, linecolor=GRID, tickfont={"color": GREY})
    figure.update_yaxes(
        gridcolor=GRID, griddash="dot", zerolinecolor=GRID, tickfont={"color": GREY}
    )
    return figure


def coverage_heatmap(
    coverage: pd.DataFrame, first_year: int, last_year: int
) -> go.Figure:
    """Nombre d'années disponibles par société et indicateur (0 = aucune donnée)."""
    labels = [INDICATOR_LABELS.get(code, code) for code in coverage.columns]
    figure = go.Figure(
        go.Heatmap(
            z=coverage.to_numpy(),
            x=labels,
            y=list(coverage.index),
            text=coverage.map(lambda count: str(count) if count else ""),
            texttemplate="%{text}",
            colorscale=[[0, "#F3F6F5"], [0.01, "#CFE5DB"], [1, GREEN]],
            zmin=0,
            zmax=max(int(coverage.to_numpy().max()), 1),
            showscale=False,
            xgap=2,
            ygap=2,
            hovertemplate="%{y}<br>%{x} : %{z} année(s)<extra></extra>",
        )
    )
    figure.update_yaxes(autorange="reversed")
    figure.update_xaxes(tickangle=-35)
    apply_style(
        figure,
        "Couverture des données vérifiées",
        f"Nombre d'années disponibles par société et indicateur ({first_year} à {last_year})",
    )
    figure.update_layout(height=560)
    return figure


def _pct(value: float | None) -> str:
    """+17,3 % (format français), ou « n.d. » si non calculable."""
    if value is None:
        return "n.d."
    return f"{value:+.1f} %".replace(".", ",")


def growth_bars(finding: Finding) -> go.Figure:
    """Constat 1 : chiffre d'affaires et résultat net total, deux années côte à côte.

    Deux panneaux à échelle propre, car le résultat est dix fois plus petit que
    le chiffre d'affaires.
    """
    metrics = finding.metrics
    first, last = metrics["first_year"], metrics["last_year"]
    panels = [
        ("REVENUE", metrics["revenue_growth_pct"]),
        ("NET_INCOME", metrics["net_income_growth_pct"]),
    ]
    figure = make_subplots(
        rows=1,
        cols=2,
        subplot_titles=[
            f"{INDICATOR_LABELS[code]} total : {_pct(growth)}"
            if code == "NET_INCOME"
            else f"{INDICATOR_LABELS[code]} : {_pct(growth)}"
            for code, growth in panels
        ],
        horizontal_spacing=0.12,
    )
    for column, (code, _growth) in enumerate(panels, start=1):
        values = finding.table.loc[[first, last], code] / MILLION
        figure.add_trace(
            go.Bar(
                x=[str(first), str(last)],
                y=values,
                marker_color=[GREY, GREEN],
                text=values,
                texttemplate="%{text:,.2f}",
                textposition="outside",
                cliponaxis=False,
                hovertemplate="%{x} : %{y:,.2f} M MAD<extra></extra>",
                showlegend=False,
            ),
            row=1,
            col=column,
        )
        figure.update_yaxes(
            title_text="Millions de MAD" if column == 1 else None,
            rangemode="tozero",
            range=[0, float(values.max()) * 1.2],
            row=1,
            col=column,
        )
    apply_style(
        figure,
        f"{finding.issuer} : l'activité et le résultat progressent en {last}",
        f"Comptes consolidés, en millions de MAD, {first} et {last}",
    )
    _leave_room_for_panel_titles(figure)
    figure.update_layout(height=460)
    return figure


def _leave_room_for_panel_titles(figure: go.Figure) -> None:
    """Titre et sous-titre en haut, titres des panneaux nettement en dessous."""
    figure.update_layout(
        margin={"t": 100},
        title={"y": 1, "yref": "container", "yanchor": "top", "pad": {"t": 12}},
    )


def profit_trajectory_chart(finding: Finding) -> go.Figure:
    """Constat 2 : le résultat seul, par année (pas de second axe ni de série macro)."""
    indicator = finding.metrics["indicator"]
    series = finding.table[indicator] / MILLION
    years = [str(year) for year in series.index]
    colors = [GREEN] + [RED] * (len(series) - 1)
    figure = go.Figure(
        go.Bar(
            x=years,
            y=series,
            marker_color=colors,
            text=series,
            texttemplate="%{text:,.0f}",
            textposition="outside",
            cliponaxis=False,
            hovertemplate="%{x} : %{y:,.0f} M MAD<extra></extra>",
        )
    )
    figure.update_yaxes(
        title_text="Millions de MAD",
        rangemode="tozero",
        range=[0, float(series.max()) * 1.15],
    )
    figure.update_xaxes(type="category")
    apply_style(
        figure,
        f"{finding.issuer} : {INDICATOR_LABELS[indicator].lower()} "
        f"{_pct(finding.metrics['change_over_period_pct'])} "
        f"entre {finding.metrics['first_year']} et {finding.metrics['last_year']}",
        "Comptes consolidés, en millions de MAD (valeurs publiées arrondies au million)",
    )
    figure.update_layout(height=420, showlegend=False)
    return figure


def balance_sheet_chart(finding: Finding) -> go.Figure:
    """Constat 3 : capitaux propres et total du bilan (gauche), autonomie (droite)."""
    table = finding.table / MILLION
    years = [str(year) for year in table.index]
    autonomy = finding.metrics["equity_ratio_pct"]
    figure = make_subplots(
        rows=1,
        cols=2,
        column_widths=[0.62, 0.38],
        subplot_titles=[
            "Capitaux propres et total du bilan (M MAD)",
            "Autonomie financière (CP / total du bilan)",
        ],
        horizontal_spacing=0.1,
    )
    for code, label, color in [
        ("TOTAL_LIABILITIES_AND_EQUITY", "Total du bilan", "#B9C7C1"),
        ("EQUITY", "Capitaux propres", GREEN),
    ]:
        figure.add_trace(
            go.Bar(
                x=years,
                y=table[code],
                name=label,
                marker_color=color,
                text=table[code],
                texttemplate="%{text:,.0f}",
                textposition="outside",
                cliponaxis=False,
                hovertemplate=f"{label} %{{x}} : %{{y:,.2f}} M MAD<extra></extra>",
            ),
            row=1,
            col=1,
        )
    ratio_years = [str(year) for year in autonomy]
    ratio_values = list(autonomy.values())
    figure.add_trace(
        go.Scatter(
            x=ratio_years,
            y=ratio_values,
            mode="lines+markers+text",
            name="Autonomie financière",
            line={"color": GOLD, "width": 3},
            marker={"size": 9},
            text=ratio_values,
            texttemplate="%{text:.1f} %",
            textposition="top center",
            hovertemplate="%{x} : %{y:.1f} %<extra></extra>",
            showlegend=False,
        ),
        row=1,
        col=2,
    )
    figure.update_yaxes(
        range=[0, float(table.max().max()) * 1.15],
        tickformat=",.0f",  # 1 000, 2 000… comme les étiquettes des barres
        row=1,
        col=1,
    )
    figure.update_yaxes(range=[0, 100], ticksuffix=" %", row=1, col=2)
    figure.update_xaxes(type="category")
    apply_style(
        figure,
        f"{finding.issuer} : les capitaux propres bondissent en "
        f"{finding.metrics['last_year']}, l'autonomie financière reste stable",
        "Comptes consolidés ; total du bilan = total passif (égal au total actif)",
    )
    _leave_room_for_panel_titles(figure)
    figure.update_layout(
        height=480,
        barmode="group",
        legend={"orientation": "h", "y": -0.12, "x": 0},
    )
    return figure


CLUSTER_COLORS = [GREEN, GOLD, RED, GREY, GREEN_LIGHT]


def cluster_scatter(
    features: Features, result: ClusteringResult, title: str, subtitle: str
) -> go.Figure:
    """Autonomie financière (Y) × total du bilan en M MAD, échelle log (X).

    Une étiquette par point (« Sothema 2025 ») et une couleur par groupe.
    Les graduations de l'axe X et la place des étiquettes sont calculées selon
    l'étendue des données, pour éviter les chevauchements.
    """
    values = features.values
    from moroccan_markets_ai.analysis.clustering import LOG_TOTAL

    total_mmad = np.exp(values[LOG_TOTAL]) / MILLION
    equity_ratio = values["EQUITY_RATIO"]
    x_low = float(total_mmad.min()) / X_PADDING
    x_high = float(total_mmad.max()) * X_PADDING
    # Haut de l'axe : 1,25 × le maximum, arrondi à la dizaine (au plus 100 %).
    y_high = min(100.0, float(np.ceil(equity_ratio.max() * 1.25 / 10) * 10))
    log_low, log_high = np.log10(x_low), np.log10(x_high)
    positions = dict(
        zip(
            values.index,
            label_positions(
                ((np.log10(total_mmad) - log_low) / (log_high - log_low)).tolist(),
                (equity_ratio / y_high).tolist(),
                list(values.index),
            ),
            strict=True,
        )
    )
    figure = go.Figure()
    for group, name in result.names.items():
        members = result.labels[result.labels == group].index
        figure.add_trace(
            go.Scatter(
                x=total_mmad[members],
                y=equity_ratio[members],
                mode="markers+text",
                name=f"Groupe {group} — {name}",
                text=list(members),
                textposition=[positions[label] for label in members],
                textfont={"size": 11},
                cliponaxis=False,  # une étiquette au bord n'est jamais coupée
                marker={
                    "size": 12,
                    "color": CLUSTER_COLORS[(group - 1) % len(CLUSTER_COLORS)],
                    "line": {"width": 1, "color": "white"},
                },
                hovertemplate=(
                    "%{text}<br>Total du bilan : %{x:,.0f} M MAD"
                    "<br>Autonomie : %{y:.1f} %<extra></extra>"
                ),
            )
        )
    ticks = log_ticks(x_low, x_high)
    figure.update_xaxes(
        type="log",
        title_text="Total du bilan (millions de MAD, échelle logarithmique)",
        range=[log_low, log_high],
        tickmode="array",
        tickvals=ticks,
        ticktext=[f"{tick:,.0f}".replace(",", " ") for tick in ticks],
        showgrid=True,
        gridcolor=GRID,
    )
    figure.update_yaxes(
        title_text="Autonomie financière (%)",
        range=[0, y_high],
        ticksuffix=" %",
    )
    apply_style(figure, title, subtitle)
    figure.update_layout(
        height=SCATTER_HEIGHT,
        legend={"orientation": "h", "y": -0.2, "x": 0, "yanchor": "top"},
        margin={"b": 120},
    )
    return figure


# Graduations « rondes » d'un axe logarithmique, de la plus simple à la plus fine.
LOG_TICK_MANTISSAS = ((1, 2, 5), (1, 2, 3, 5), (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8))
X_PADDING = 1.5  # marge de part et d'autre des points, en facteur multiplicatif
MIN_TICK_GAP = 0.073  # écart minimal entre graduations (fraction de l'axe, ~55 px)


def log_ticks(low: float, high: float, min_ticks: int = 4) -> list[float]:
    """Graduations rondes entre ``low`` et ``high`` sur un axe logarithmique.

    Retient la série la plus simple (1-2-5, puis 1-2-3-5, puis plus fine) qui
    donne au moins ``min_ticks`` graduations assez espacées pour que leurs
    libellés ne se chevauchent pas.
    """
    span = np.log10(high) - np.log10(low)
    first, last = int(np.floor(np.log10(low))), int(np.ceil(np.log10(high)))
    candidates: list[float] = []
    for mantissas in LOG_TICK_MANTISSAS:
        ticks = sorted(
            m * 10**exponent
            for exponent in range(first, last + 1)
            for m in mantissas
            if low <= m * 10**exponent <= high
        )
        gaps = np.diff(np.log10(ticks)) / span if len(ticks) > 1 else []
        if len(ticks) >= min_ticks and all(gap >= MIN_TICK_GAP for gap in gaps):
            return [float(t) for t in ticks]
        if len(ticks) > len(candidates) and all(gap >= MIN_TICK_GAP for gap in gaps):
            candidates = [float(t) for t in ticks]
    return candidates


# Taille approximative d'une étiquette (police 11 px), en fraction de la zone de
# tracé : ~660 px de large (cellule de notebook) et SCATTER_HEIGHT − 200 px de haut.
SCATTER_HEIGHT = 600
LABEL_CHAR_WIDTH = 6.3 / 660
LABEL_HEIGHT = 15 / (SCATTER_HEIGHT - 200)
MARKER_HALF = 0.012
LABEL_CANDIDATES = (
    "top center",
    "bottom center",
    "middle right",
    "middle left",
    "top right",
    "bottom right",
    "top left",
    "bottom left",
)
POINT_OVERLAP_WEIGHT = 3.0  # recouvrir un point gêne plus que frôler une étiquette


def label_boxes(
    x: float, y: float, text: str, position: str
) -> tuple[float, float, float, float]:
    """Boîte (x0, y0, x1, y1) d'une étiquette, en coordonnées normalisées 0-1."""
    width, height = len(text) * LABEL_CHAR_WIDTH, LABEL_HEIGHT
    vertical, horizontal = position.split()
    dy = MARKER_HALF + height / 2
    dx = MARKER_HALF + width / 2
    center_y = y + {"top": dy, "middle": 0.0, "bottom": -dy}[vertical]
    center_x = x + {"left": -dx, "center": 0.0, "right": dx}[horizontal]
    return (
        center_x - width / 2,
        center_y - height / 2,
        center_x + width / 2,
        center_y + height / 2,
    )


def _overlap(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    return max(width, 0.0) * max(height, 0.0)


def label_positions(x: list[float], y: list[float], texts: list[str]) -> list[str]:
    """Position de chaque étiquette qui chevauche le moins les autres et les points.

    Les étiquettes ne se gênent qu'entre points voisins : les points sont donc
    répartis en groupes de voisins. Dans un groupe d'au plus
    ``EXHAUSTIVE_GROUP_SIZE`` points, toutes les combinaisons sont essayées et
    la moins chevauchante est retenue ; au-delà, des passes successives
    replacent chaque étiquette au mieux jusqu'à stabilité. À chevauchement
    égal, l'ordre de ``LABEL_CANDIDATES`` (au-dessus, au-dessous, à droite, à
    gauche, puis les coins) départage. Le résultat est déterministe.
    """
    n = len(texts)
    points = [
        (px - MARKER_HALF, py - MARKER_HALF, px + MARKER_HALF, py + MARKER_HALF)
        for px, py in zip(x, y, strict=True)
    ]
    boxes = [
        {p: label_boxes(x[i], y[i], texts[i], p) for p in LABEL_CANDIDATES}
        for i in range(n)
    ]
    # Coût propre : recouvrement des autres points et surface hors du graphique.
    own = [
        {
            p: POINT_OVERLAP_WEIGHT
            * sum(_overlap(box, pt) for j, pt in enumerate(points) if j != i)
            + (max(0.0, -box[0]) + max(0.0, box[2] - 1)) * LABEL_HEIGHT
            for p, box in boxes[i].items()
        }
        for i in range(n)
    ]

    def pair(i: int, pi: str, j: int, pj: str) -> float:
        return _overlap(boxes[i][pi], boxes[j][pj])

    chosen = [LABEL_CANDIDATES[0]] * n
    for group in _neighbour_groups(boxes, points):
        if len(group) <= EXHAUSTIVE_GROUP_SIZE:
            positions = _place_exhaustive(group, own, pair)
        else:
            positions = _place_iteratively(group, own, pair)
        for i, position in zip(group, positions, strict=True):
            chosen[i] = position
    return chosen


def _place_exhaustive(group: list[int], own: list[dict], pair) -> tuple[str, ...]:
    """Toutes les combinaisons de positions du groupe ; la moins coûteuse gagne."""

    def total(combo: tuple[str, ...]) -> float:
        return sum(own[i][p] for i, p in zip(group, combo, strict=True)) + sum(
            pair(group[a], combo[a], group[b], combo[b])
            for a, b in combinations(range(len(group)), 2)
        )

    return min(product(LABEL_CANDIDATES, repeat=len(group)), key=total)


def _place_iteratively(group: list[int], own: list[dict], pair) -> list[str]:
    """Passes successives : chaque étiquette prend sa meilleure position."""
    chosen = {i: LABEL_CANDIDATES[0] for i in group}

    def cost(i: int, position: str) -> float:
        return own[i][position] + sum(
            pair(i, position, j, chosen[j]) for j in group if j != i
        )

    for _ in range(20):  # borne de sécurité ; quelques passes suffisent
        changed = False
        for i in group:
            best = min(LABEL_CANDIDATES, key=lambda p, i=i: cost(i, p))
            if cost(i, best) < cost(i, chosen[i]) - 1e-12:
                chosen[i], changed = best, True
        if not changed:
            break
    return [chosen[i] for i in group]


EXHAUSTIVE_GROUP_SIZE = 5  # 8^5 = 32 768 combinaisons au plus par groupe


def _neighbour_groups(
    boxes: list[dict[str, tuple[float, float, float, float]]],
    points: list[tuple[float, float, float, float]],
) -> list[list[int]]:
    """Groupes de points dont les étiquettes possibles peuvent se chevaucher."""
    hulls = [
        (
            min(b[0] for b in candidates.values()),
            min(b[1] for b in candidates.values()),
            max(b[2] for b in candidates.values()),
            max(b[3] for b in candidates.values()),
        )
        for candidates in boxes
    ]
    parent = list(range(len(boxes)))

    def root(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    for i, j in combinations(range(len(boxes)), 2):
        if _overlap(hulls[i], hulls[j]) > 0 or _overlap(hulls[i], points[j]) > 0:
            parent[root(j)] = root(i)
    groups: dict[int, list[int]] = {}
    for i in range(len(boxes)):
        groups.setdefault(root(i), []).append(i)
    return sorted(groups.values())


# --- Graphiques de l'application Streamlit -----------------------------------


def _short_name(name: str) -> str:
    return name.title() if name.isupper() else name


def growth_by_company_chart(growth: pd.DataFrame, indicator_label: str) -> go.Figure:
    """Dernière croissance disponible par société (barres horizontales, année en étiquette)."""
    frame = growth.sort_values("value_pct")
    labels = [
        f"{_short_name(name)} ({year})"
        for name, year in zip(frame["company_name"], frame["fiscal_year"], strict=True)
    ]
    figure = go.Figure(
        go.Bar(
            x=frame["value_pct"],
            y=labels,
            orientation="h",
            marker_color=[GREEN if value >= 0 else RED for value in frame["value_pct"]],
            text=frame["value_pct"],
            texttemplate="%{text:+.1f} %",
            textposition="outside",
            cliponaxis=False,
            hovertemplate="%{y} : %{x:+.1f} %<extra></extra>",
        )
    )
    # marge autour des barres : les étiquettes ne touchent jamais les noms
    low = min(0.0, float(frame["value_pct"].min()))
    high = max(0.0, float(frame["value_pct"].max()))
    pad = max(high - low, 1.0) * 0.10
    figure.update_xaxes(
        ticksuffix=" %",
        zeroline=True,
        zerolinecolor=GREY,
        range=[low - (pad if low < 0 else 0), high + pad],
    )
    figure.update_yaxes(
        automargin=True, ticklabelstandoff=10
    )  # noms de sociétés jamais coupés
    apply_style(
        figure,
        f"Croissance annuelle : {indicator_label.lower()}",
        "Dernière évolution disponible par société (année N par rapport à N-1)",
    )
    figure.update_layout(
        height=max(260, 70 + 42 * len(frame)), margin={"l": 140, "r": 70}
    )
    return figure


def inflation_chart(annual: pd.DataFrame, monthly: pd.DataFrame) -> go.Figure:
    """Inflation annuelle (Banque mondiale) et glissement annuel mensuel de l'indice HCP."""
    figure = go.Figure()
    figure.add_trace(
        go.Scatter(
            x=monthly["month"],
            y=monthly["yoy_pct"],
            mode="lines",
            name="Glissement annuel de l'indice des prix (HCP, mensuel)",
            line={"color": GOLD, "width": 2},
            hovertemplate="%{x|%m/%Y} : %{y:.1f} %<extra></extra>",
        )
    )
    figure.add_trace(
        go.Scatter(
            x=pd.to_datetime(annual["year"].astype(str) + "-07-01"),
            y=annual["inflation_pct"],
            mode="lines+markers",
            name="Inflation annuelle (Banque mondiale)",
            line={"color": GREEN, "width": 2, "dash": "dot"},
            marker={"size": 8},
            customdata=annual["year"],
            hovertemplate="%{customdata} : %{y:.1f} %<extra></extra>",
        )
    )
    figure.update_yaxes(ticksuffix=" %", zeroline=True, zerolinecolor=GREY)
    apply_style(
        figure,
        "Inflation au Maroc",
        "Glissement HCP = indice(mois) / indice(même mois N-1) − 1",
    )
    figure.update_layout(height=420, legend={"orientation": "h", "y": -0.15, "x": 0})
    return figure


def company_history_chart(
    revenue: pd.DataFrame, revenue_label: str, net_income: pd.DataFrame, net_label: str
) -> go.Figure:
    """Revenus et résultat net par année (seulement les années publiées)."""
    figure = go.Figure()
    for frame, label, color in [
        (revenue, revenue_label, GREEN),
        (net_income, net_label, GOLD),
    ]:
        if frame.empty:
            continue
        figure.add_trace(
            go.Bar(
                x=frame["fiscal_year"].astype(str),
                y=frame["value_mmad"],
                name=label,
                marker_color=color,
                text=frame["value_mmad"],
                texttemplate="%{text:,.2f}",
                textposition="outside",
                cliponaxis=False,
                hovertemplate=f"{label} %{{x}} : %{{y:,.2f}} M MAD<extra></extra>",
            )
        )
    figure.update_xaxes(type="category")
    figure.update_yaxes(
        title_text="Millions de MAD", tickformat=",.0f", rangemode="tozero"
    )
    apply_style(
        figure, "Revenus et résultat net", "En millions de MAD, exercices publiés"
    )
    figure.update_layout(
        height=420, barmode="group", legend={"orientation": "h", "y": -0.15, "x": 0}
    )
    return figure


def margin_chart(series: pd.DataFrame, label: str) -> go.Figure:
    """Marge (ou ratio sectoriel) par année, en %."""
    figure = go.Figure(
        go.Scatter(
            x=series["fiscal_year"].astype(str),
            y=series["value_pct"],
            mode="lines+markers+text",
            line={"color": GREEN, "width": 3},
            marker={"size": 10},
            text=series["value_pct"],
            texttemplate="%{text:.1f} %",
            textposition="top center",
            hovertemplate="%{x} : %{y:.1f} %<extra></extra>",
        )
    )
    figure.update_xaxes(type="category")
    top = max(10.0, float(series["value_pct"].max()) * 1.3)
    figure.update_yaxes(
        range=[min(0.0, float(series["value_pct"].min()) * 1.3), top], ticksuffix=" %"
    )
    apply_style(
        figure,
        label,
        "En % ; calculé seulement si les deux termes existent la même année",
    )
    figure.update_layout(height=360, showlegend=False)
    return figure
