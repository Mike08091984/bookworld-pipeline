# BookWorld — Pipeline de données « ventes par pays »

Projet de centralisation des données de BookWorld (vente de livres en ligne) :
extraction depuis 4 sources, nettoyage, agrégation des ventes par pays,
stockage dans une base SQLite conforme au RGPD et exposition via une API REST sécurisée par jeton.

```
CSV (ventes) ─┐
SQLite (réf.) ─┤                                                   ┌─> GET /health
Site web ─────┼─> Extraction ─> Nettoyage ─> Agrégation ─> SQLite ─┤
API change ───┘                                                    └─> GET /sales-by-country
```

## Structure du projet

| Fichier / dossier | Rôle |
|---|---|
| `pipeline.py` | Pipeline complet : extraction (CSV, SQLite, scraping, API Frankfurter), nettoyage, agrégation, chargement de la base finale. Point d'entrée : `python pipeline.py` |
| `queries.sql` | Version lisible des requêtes SQL d'extraction sur la base de référence (+ requête de contrôle) |
| `schema_final.sql` | Structure (DDL) de la base finale, exécutée par le pipeline |
| `api.py` | API REST FastAPI avec authentification par jeton (Bearer token) |
| `data/raw/` | Données sources fournies : `sales_raw.csv`, `bookworld_reference.db` |
| `data/bookworld_final.db` | Base finale produite par le pipeline (sans données personnelles) |
| `data/rejected_rows.csv` | Lignes écartées au nettoyage et motif (sans données personnelles) |
| `export.py` | Génère les jeux de données pour la visualisation et le tableau de bord. Point d'entrée : `python export.py` |
| `data/exports/` | Jeux de données prêts à visualiser : 6 fichiers CSV + `bookworld_datasets.xlsx` (un onglet par jeu + onglet « Lisez-moi ») |
| `docs/dashboard.html` | Tableau de bord interactif (s'ouvre dans le navigateur, sans installation) |
| `docs/dashboard_template.html` | Modèle du tableau de bord, rempli par `export.py` |
| `docs/schema_bdd.png` | Schéma de la base finale |
| `docs/rapport_final.docx` | Rapport final |
| `requirements.txt` | Dépendances Python |
| `.env.example` | Modèle du fichier de configuration du jeton d'API |

## 1. Installer les dépendances

Prérequis : Python 3.10 ou plus.

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

## 2. Exécuter le pipeline

```bash
python pipeline.py
```

Le script :
1. lit `data/raw/sales_raw.csv` et `data/raw/bookworld_reference.db` ;
2. scrape la **première page** de https://books.toscrape.com/ (titres et prix en £) ;
3. récupère le taux GBP → EUR sur l'API Frankfurter (avec repli sur le dernier taux connu si l'API est indisponible) ;
4. nettoie les ventes et **supprime les noms et prénoms des clients** (RGPD) ;
5. calcule l'agrégation `sales_by_country` ;
6. (re)crée `data/bookworld_final.db` à partir de `schema_final.sql`.

Le résultat est affiché dans la console et le détail des étapes est journalisé.

## 2 bis. Générer les jeux de données pour la visualisation

```bash
python export.py
```

| Fichier (`data/exports/`) | Contenu | Lignes |
|---|---|---|
| `sales_detail.csv` | Détail des ventes (1 ligne = 1 commande) avec pays, région, canal, titre du livre, CA £ et € | 240 |
| `sales_by_country.csv` | Indicateur métier : ventes par pays (+ panier moyen) | 8 |
| `sales_by_month.csv` | Évolution mensuelle (janvier à juin 2025) | 6 |
| `sales_by_channel.csv` | Ventes par canal (Website, Mobile App, Marketplace) | 3 |
| `sales_by_book.csv` | Ventes par livre | 20 |
| `sales_by_country_channel.csv` | Croisement pays × canal (tableau croisé, carte de chaleur) | 24 |
| `bookworld_datasets.xlsx` | Tous les jeux ci-dessus, un onglet chacun, avec le dictionnaire des colonnes | — |

- **Excel** : ouvrir `bookworld_datasets.xlsx` (filtres et en-têtes figés déjà en place).
- **Power BI / Tableau** : importer `sales_detail.csv` (table de faits la plus complète) ; séparateur virgule, décimales avec un point, encodage UTF-8.
- **Python** : `pandas.read_csv("data/exports/sales_detail.csv")`.
- **Tableau de bord prêt à l'emploi** : double-cliquer sur `docs/dashboard.html`. Filtres par pays, canal et mois, bascule € / £, infobulles au survol, tableau des données sous chaque graphique.

Aucun de ces fichiers ne contient de donnée personnelle.

## 3. Lancer l'API

1. Créer le fichier `.env` à partir du modèle et y mettre un jeton secret :

   ```bash
   cp .env.example .env                       # Windows : copy .env.example .env
   python -c "import secrets; print(secrets.token_urlsafe(32))"   # génère un jeton
   ```
   puis remplacer la valeur de `BOOKWORLD_API_TOKEN` dans `.env`.
   (Alternative : définir la variable d'environnement `BOOKWORLD_API_TOKEN`.)

2. Démarrer le serveur :

   ```bash
   uvicorn api:app --reload
   ```

3. Documentation interactive (Swagger) : http://127.0.0.1:8000/docs

## 4. Utiliser l'authentification par jeton

Toutes les routes de données exigent l'en-tête :

```
Authorization: Bearer <votre_jeton>
```

| Endpoint | Auth | Description |
|---|---|---|
| `GET /health` | non | État de l'API et de la base (`status: ok` ou `degraded`) |
| `GET /sales-by-country` | oui | Ventes agrégées par pays. Paramètres optionnels : `sort_by` (`total_revenue_eur`, `total_revenue_gbp`, `total_orders`, `total_quantity`, `country_code`), `order` (`asc`/`desc`), `limit` (1-100) |
| `GET /sales-by-country/{country_code}` | oui | Ventes d'un pays (ex. `FR`) |

Exemples :

```bash
curl http://127.0.0.1:8000/health
curl -H "Authorization: Bearer <votre_jeton>" "http://127.0.0.1:8000/sales-by-country?sort_by=total_orders&limit=3"
```

```powershell
Invoke-RestMethod http://127.0.0.1:8000/sales-by-country -Headers @{ Authorization = "Bearer <votre_jeton>" }
```

Codes de réponse : `401` jeton absent, `403` jeton invalide, `404` pays inconnu, `422` paramètre invalide, `503` base absente ou jeton serveur non configuré.

> Le fichier `.env` est exclu du dépôt par `.gitignore` : le jeton n'est jamais publié sur GitHub.

## 5. Publier sur GitHub avec une clé SSH

```bash
ssh-keygen -t ed25519 -C "votre_email"       # crée la clé (~/.ssh/id_ed25519)
# copier le contenu de ~/.ssh/id_ed25519.pub dans GitHub > Settings > SSH and GPG keys
ssh -T git@github.com                         # vérifie la connexion

git init
git add .
git commit -m "Pipeline BookWorld : extraction, nettoyage, base finale et API"
git branch -M main
git remote add origin git@github.com:<utilisateur>/bookworld.git
git push -u origin main
```
