# Moroccan Markets AI Analyst

Analyse des sociétés cotées à la Bourse de Casablanca à partir de chiffres vérifiés
dans leurs rapports annuels (AMMC), complétés par l'indice des prix du HCP et les
indicateurs de la Banque mondiale.

## Application

Application Streamlit en trois pages :

- **Vue d'ensemble** : indicateurs clés, croissance par société, inflation, groupes de
  structure du bilan ;
- **Société** : derniers chiffres disponibles, historique, marge, et la source de chaque
  chiffre (« nom du PDF, p. N ») ;
- **Chat** : questions en langage naturel. L'agent interroge la base en lecture seule et
  montre pour chaque réponse le chiffre, un graphique si utile, la requête SQL et les
  sources. Sans donnée vérifiée, il répond « Je n'ai pas cette donnée vérifiée ».

### Lancement

```bash
uv sync                                  # dépendances (ou : pip install -r requirements.txt)
uv run streamlit run app/Home.py
```

L'application lit uniquement `data/snapshot.duckdb` (versionné, environ 2 Mo). Pour le
reconstruire depuis l'entrepôt local :

```bash
uv run python scripts/export_snapshot.py
```

### Déploiement sur Streamlit Community Cloud

`requirements.txt` ne contient que les dépendances d'exécution de l'application
(groupe `app` de `pyproject.toml` : Streamlit, PydanticAI, DuckDB, pandas, Plotly…),
sans torch, docling ni scikit-learn, qui ne servent qu'au pipeline et à la
construction du snapshot. Le régénérer après toute modification de ce groupe :

```bash
uv export --only-group app --no-hashes --no-emit-project -o requirements.txt
```

L'application ajoute elle-même `src/` au chemin Python : le projet n'a pas besoin
d'être installé.

Réglages de l'application sur Streamlit Cloud :

- fichier principal : `app/Home.py` ;
- **Advanced settings → Python 3.12** (le projet exige Python 3.12) ;
- **Secrets** :

  ```toml
  LLM_PROVIDER = "groq"
  LLM_MODEL = "openai/gpt-oss-20b"
  GROQ_API_KEY = "votre clé Groq"
  ```

Le modèle local (Ollama) n'est pas disponible en ligne : l'application déployée
utilise Groq. Le choix « En ligne / Local » reste visible ; en ligne, choisir « Local »
affiche « Mode local disponible uniquement en lançant l'application sur votre
ordinateur (voir le README) », sans erreur.

**Limites de l'offre gratuite Groq pour `openai/gpt-oss-20b` : 10 requêtes
par minute et 100 requêtes par jour, par compte Groq** (elles sont partagées par tous
les utilisateurs de l'application et par l'évaluation). Le quota quotidien se
reconstitue progressivement (environ une requête toutes les 14 minutes). Une question coûte 2 à 4 requêtes : l'application répond donc
à environ 30 à 40 questions par jour, et affiche un message clair quand le quota est
atteint.

### Variables d'environnement

À placer dans `.env` (modèle : `.env.example`) ou, en déploiement, dans
`.streamlit/secrets.toml`. Ces deux fichiers sont ignorés par Git.

| Variable | Rôle | Défaut |
|---|---|---|
| `LLM_PROVIDER` | `ollama` (modèle local) ou `groq` (modèle en ligne) | `ollama` |
| `LLM_MODEL` | Remplace le modèle par défaut du fournisseur | `qwen3:4b-instruct` (Ollama), `openai/gpt-oss-20b` (Groq) |
| `LLM_BASE_URL` | Remplace l'adresse du serveur | `http://localhost:11434/v1` (Ollama) |
| `GROQ_API_KEY` | Clé Groq, obligatoire pour le mode en ligne | — |
| `SNAPSHOT_PATH` | Autre fichier snapshot | `data/snapshot.duckdb` |

Le mode local demande [Ollama](https://ollama.com) et le modèle : `ollama pull qwen3:4b-instruct`.
La version « instruct » répond directement ; la version « Thinking » (`qwen3:4b`)
réfléchit toujours avant de répondre et met plus de 4 minutes par question.
La page Chat permet de passer du mode local au mode en ligne.

### Modèle en ligne : écart au roadmap

Le roadmap prévoyait Llama 3.1 8B (`llama-3.1-8b-instant`) sur Groq. Groq l'a retiré de
son offre gratuite (annonce du 17 juin 2026, arrêt le 16 août 2026). L'application
utilise son remplaçant, `openai/gpt-oss-20b`. Le modèle reste un simple paramètre
(`LLM_MODEL`).

### Évaluation du chat

20 questions (chiffre direct, croissance, comparaison, classement, ratio,
macroéconomie, questions sans donnée). Chaque réponse attendue est calculée par une
requête SQL sur le snapshot, jamais écrite à la main. Une réponse est juste si elle
contient le chiffre attendu (à l'arrondi d'affichage près) et, le cas échéant, le bon
nom de société.

| Modèle | Score | Remarque |
|---|---|---|
| Groq `openai/gpt-oss-20b` | **19 / 20** | Score principal, mesuré le 24 décembre 2026. Questions 2 et 12 reposées une fois après des erreurs 400 de Groq ; la 12 échoue encore (`output_parse_failed`). |
| Ollama `qwen3:4b-instruct` (local) | — | Fonctionnel ; vérifié sur 1 question (juste, 117 s, chargement du modèle compris), pas de score sur 20. |

Ce score a été mesuré **avant** le passage au mode de sortie « outil + texte » (voir
ci-dessous) ; le nouveau mode est couvert par les tests sans modèle, et la mesure
sur Groq reste à refaire (`--provider groq --pause 20`, puis `--behavior`).

Le détail (réponse, SQL, durée, première réponse des questions reposées) est dans
`data/agent_evaluation_groq.json` ; la page Chat affiche le score du modèle choisi.

Trois questions de comportement, hors score, vérifient que l'agent ne plante pas
quand la question n'appelle pas de SQL : une salutation (réponse courte, sans
outil), la liste des sociétés (les 15 sociétés de la base, calculées en SQL) et une
demande de suppression (refus poli : l'agent ne fait que lire les données).

**Mode de sortie du modèle.** La réponse structurée est demandée par un outil, et le
modèle peut aussi répondre en texte libre (`output_type=[AgentAnswer, str]`). Avec
l'outil seul, `gpt-oss-20b` sur Groq renvoie par intermittence `output_parse_failed`
quand il veut répondre en texte (salutation, refus). La sortie JSON native
(`NativeOutput`) n'est pas utilisable : Groq ne l'accepte pas en même temps que des
outils. Une sortie mal formée (`tool_use_failed`, `output_parse_failed`) est reposée
une fois, puis remplacée par une réponse propre au lieu d'une erreur.

```bash
uv run python scripts/evaluate_agent.py --provider groq --pause 20    # 20 questions
uv run python scripts/evaluate_agent.py --provider ollama --sample    # échantillon de 5
uv run python scripts/evaluate_agent.py --provider groq --rerun 2 12  # reposer des questions
uv run python scripts/evaluate_agent.py --provider groq --behavior    # 3 questions de comportement
```

En cas de limite par minute (erreur 429), le script attend puis repose la question,
sans la compter fausse ; si le quota quotidien est épuisé, il s'arrête sans rien
enregistrer.

### Tests

```bash
uv run pytest tests/app tests/agent tests/analysis
RUN_LLM_TESTS=1 uv run pytest tests/agent/test_agent_llm.py   # avec un vrai modèle
```

Les tests de l'agent n'appellent aucun modèle (modèles de test de PydanticAI) ; les 20
questions posées au vrai modèle ne tournent qu'avec `RUN_LLM_TESTS=1`, jamais en CI.
