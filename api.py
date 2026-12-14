"""
api.py — API REST BookWorld : expose l'indicateur « ventes par pays » de la base finale.

Lancement :  uvicorn api:app --reload        (documentation interactive : http://127.0.0.1:8000/docs)

Authentification : jeton (token) dans l'en-tête HTTP
    Authorization: Bearer <BOOKWORLD_API_TOKEN>
Le jeton est lu dans la variable d'environnement BOOKWORLD_API_TOKEN ou dans le fichier .env
(jamais écrit en dur dans le code ni versionné sur GitHub).
"""

from __future__ import annotations

import os
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

BASE_DIR = Path(__file__).resolve().parent
FINAL_DB = BASE_DIR / "data" / "bookworld_final.db"
ENV_FILE = BASE_DIR / ".env"


def load_env_file(path: Path = ENV_FILE) -> None:
    """Lecture minimale d'un fichier .env (CLE=valeur), sans écraser l'environnement existant."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file()
API_TOKEN = os.getenv("BOOKWORLD_API_TOKEN", "")

app = FastAPI(
    title="BookWorld API",
    description="Ventes agrégées par pays (pipeline CSV + SQLite + scraping + API de change).",
    version="1.0.0",
)
bearer_scheme = HTTPBearer(auto_error=False)

SALES_COLUMNS = ["country_code", "country_name", "total_orders", "total_quantity",
                 "total_revenue_gbp", "total_revenue_eur", "gbp_eur_rate", "rate_date", "updated_at"]


# ---------------------------------------------------------------------------
# Sécurité
# ---------------------------------------------------------------------------
def require_token(credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme)) -> None:
    if not API_TOKEN:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Jeton serveur non configuré (BOOKWORLD_API_TOKEN).")
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Jeton manquant.",
                            headers={"WWW-Authenticate": "Bearer"})
    # compare_digest : comparaison en temps constant (évite les attaques temporelles)
    if not secrets.compare_digest(credentials.credentials, API_TOKEN):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Jeton invalide.")


# ---------------------------------------------------------------------------
# Accès base
# ---------------------------------------------------------------------------
def get_connection() -> sqlite3.Connection:
    if not FINAL_DB.exists():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Base finale absente : lancez d'abord `python pipeline.py`.")
    # ouverture en lecture seule : l'API ne modifie jamais les données
    con = sqlite3.connect(f"file:{FINAL_DB.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.get("/health", tags=["Monitoring"])
def health() -> dict:
    """Indique si l'API fonctionne et si la base finale est lisible (sans authentification)."""
    try:
        with closing(get_connection()) as con:
            countries = con.execute("SELECT COUNT(*) FROM sales_by_country").fetchone()[0]
            last_update = con.execute("SELECT MAX(updated_at) FROM sales_by_country").fetchone()[0]
        return {"status": "ok", "database": "ok", "countries": countries, "last_update": last_update}
    except (HTTPException, sqlite3.Error) as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        return {"status": "degraded", "database": "unavailable", "detail": detail}


@app.get("/sales-by-country", tags=["Ventes"], dependencies=[Depends(require_token)])
def sales_by_country(
    sort_by: Literal["total_revenue_eur", "total_revenue_gbp", "total_orders",
                     "total_quantity", "country_code"] = "total_revenue_eur",
    order: Literal["asc", "desc"] = "desc",
    limit: int | None = Query(None, ge=1, le=100, description="Nombre maximum de pays"),
) -> dict:
    """Ventes agrégées par pays (commandes, quantités, chiffre d'affaires en GBP et en EUR)."""
    # sort_by / order sont restreints par Literal : pas d'injection SQL possible
    sql = f"SELECT {', '.join(SALES_COLUMNS)} FROM sales_by_country ORDER BY {sort_by} {order.upper()}"
    params: tuple = ()
    if limit:
        sql += " LIMIT ?"
        params = (limit,)
    with closing(get_connection()) as con:
        rows = [dict(r) for r in con.execute(sql, params)]
    return {
        "count": len(rows),
        "total_revenue_eur": round(sum(r["total_revenue_eur"] for r in rows), 2),
        "data": rows,
    }


@app.get("/sales-by-country/{country_code}", tags=["Ventes"], dependencies=[Depends(require_token)])
def sales_for_country(country_code: str) -> dict:
    """Ventes agrégées d'un seul pays (code ISO à 2 lettres, ex. FR)."""
    with closing(get_connection()) as con:
        row = con.execute(
            f"SELECT {', '.join(SALES_COLUMNS)} FROM sales_by_country WHERE country_code = ?",
            (country_code.strip().upper(),),
        ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Aucune vente pour le pays {country_code!r}.")
    return dict(row)
