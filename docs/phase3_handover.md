# Rapport de passation — Phase 3 « Analyze and build » (analyse)

## Résumé

La phase 3 produit l'analyse financière reproductible de l'entrepôt DuckDB FQG
construit en phase 2. Elle livre :

- un notebook d'analyse, `notebooks/phase3_analysis.ipynb`, en 4 sections ;
- un package Python testé, `moroccan_markets_ai.analysis`, réutilisable tel
  quel par l'application Streamlit et l'agent ;
- 79 tests pytest (`tests/analysis/`), dont un test pour **chaque chiffre
  cité** dans le notebook.

Le critère de fin du roadmap est atteint : trois constats vérifiables avec
graphiques, des ratios documentés et un clustering expliqué avec ses limites.

## Ce que contient le notebook

| Section | Contenu |
|---|---|
| 1. Les données disponibles | 70 observations `VERIFIED` → 60 valeurs uniques ; couverture par société et indicateur (13 sociétés sur 15) ; contexte macro (HCP, Banque mondiale) |
| 2. Trois constats | S2M : CA +17,3 %, résultat net total +14,4 % (2024 → 2025) ; Lesieur Cristal : résultat part du groupe −96,1 % (2022 → 2025) ; Sothema : capitaux propres +55,2 % en 2025, autonomie financière stable (53,7 % à 58,0 %) |
| 3. Ratios documentés | 8 ratios (marges, ROE, autonomie, ratio sectoriel, 3 croissances) ; 36 valeurs pour 9 sociétés, chacune avec la source de ses deux termes |
| 4. Clustering | Autonomie financière + log(total du bilan) ; variante A (9 obs.) : k = 3, silhouette 0,69 ; variante B sans secteurs financiers (8 obs.) : k = 2, silhouette 0,68 ; groupes identiques sur les observations communes |

## Code

| Fichier | Rôle |
|---|---|
| `src/moroccan_markets_ai/analysis/dataset.py` | Ouverture **en lecture seule**, une valeur par clé (`v_financial_latest_available`), contrôles, couverture, séries macro |
| `src/moroccan_markets_ai/analysis/findings.py` | Les trois constats (croissances via `calculate_growth`, marges, sources PDF/page) |
| `src/moroccan_markets_ai/analysis/ratios.py` | Définitions des ratios et table « société × année × ratio » avec provenance |
| `src/moroccan_markets_ai/analysis/clustering.py` | Clustering générique (variables et secteurs exclus en paramètres), silhouette, noms de groupes, comparaison de partitions |
| `src/moroccan_markets_ai/analysis/charts.py` | Style Plotly commun et graphiques (couverture, constats, nuage de points) |
| `scripts/rebuild_manifest.py` | Reconstruit le manifeste local des PDF depuis `config/quality/ammc/fqg_pdf_sources.json` |

Correctif hors package : `_display_path` de `fqg_warehouse_pipeline.py` renvoie
désormais un chemin `as_posix()` (le test de portabilité échouait sous Windows).

Dépendances ajoutées : `plotly`, `scikit-learn` ; en développement `ipykernel`
et `nbformat` (rendu des graphiques dans le notebook).

## Règles d'analyse appliquées

1. Base ouverte en lecture seule ; une valeur par (société, année, indicateur,
   périmètre).
2. Aucune imputation : un ratio n'existe que si ses deux termes existent pour
   la même société, la même année et le même périmètre, en MAD.
3. Résultat net : le résultat **total** s'il existe, sinon la **part du
   groupe** ; la colonne `numerator_indicator` dit lequel est utilisé.
4. ROE : capitaux propres **de fin d'année** (pas de moyenne).
5. Total du bilan : total actif s'il existe, sinon total passif.
6. Banques, assurances, foncières : pas de marge nette ni de marge
   d'exploitation ; un ratio distinct « résultat net / revenus du secteur »,
   non comparable aux industriels.
7. Croissances : années consécutives du même indicateur, via
   `calculate_growth`.

## Relancer l'analyse

Depuis la racine du dépôt (Windows, PowerShell) :

```powershell
uv sync
uv run fqg-warehouse                      # si la base n'existe pas ; doit afficher "status": "PASSED"
git restore data/warehouse/fqg_*.json     # ne jamais commiter ces rapports régénérés
uv run pytest tests/analysis tests/data/warehouse -q
uv run ruff check src/ tests/
```

Puis ouvrir `notebooks/phase3_analysis.ipynb` et exécuter toutes les cellules
(noyau de l'environnement `uv`). Sur un clone neuf, voir aussi
`docs/fqg_warehouse_handover.md` pour reconstruire la base.

Les tests sur la vraie base sont ignorés automatiquement si
`data/warehouse/moroccan_markets_fqg.duckdb` est absente (cas de la CI) ; les
tests sur données synthétiques s'exécutent partout.

## Limites

- **Couverture clairsemée.** 13 sociétés sur 15 ont des données, 9 en ont 5 ou
  moins ; STROC et TotalEnergies Marketing Maroc n'en ont aucune.
- **Peu d'années.** Les constats décrivent des évolutions sur 2 à 4 ans, pas
  des tendances de long terme ; les ratios des différentes sociétés portent
  souvent sur des années différentes.
- **Lesieur Cristal** : valeurs publiées arrondies au million ; les variations
  sont des ordres de grandeur, et l'inflation n'est présentée que comme un
  contexte.
- **Clustering** : démonstration de la méthode, pas une typologie du marché.
  9 observations pour 4 sociétés, années non indépendantes (le clustering
  retrouve surtout l'identité des sociétés), deux variables de structure du
  bilan seulement. La rentabilité n'est pas exploitable aujourd'hui (au plus
  3 observations complètes).
- **Nuage de points** : le placement des étiquettes suppose une largeur
  d'environ 660 px ; sur un écran très étroit, des étiquettes peuvent se
  rapprocher.

Point connu pour le déploiement (hors phase 3) : `hcp_processor` enregistre des
chemins Windows absolus dans `source_file`.

## Prochaine étape

Construire l'application Streamlit (pages `Overview`, `Company`, `Chat`) et
l'agent à deux outils (`run_sql` en lecture seule, `make_chart`) en
réutilisant `moroccan_markets_ai.analysis`. Quand la base comptera plus de
sociétés, relancer le notebook : `clustering.build_features` accepte d'autres
ratios (marge nette, ROE…) dès qu'ils ont assez d'observations complètes.
