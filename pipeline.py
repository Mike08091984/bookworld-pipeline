"""
pipeline.py — Pipeline de données BookWorld (extraction -> nettoyage -> agrégation -> stockage).

Sources :
  1. CSV      : data/raw/sales_raw.csv               (ventes brutes)
  2. SQLite   : data/raw/bookworld_reference.db      (référentiels pays / canaux)
  3. Site web : https://books.toscrape.com/          (catalogue, page 1 : titres + prix en GBP)
  4. API      : https://api.frankfurter.dev          (taux de change GBP -> EUR)

Sortie :
  data/bookworld_final.db  (structure : schema_final.sql)
  data/rejected_rows.csv   (lignes écartées et motif, sans donnée personnelle)

Lancement :  python pipeline.py
"""

from __future__ import annotations

import csv
import html
import logging
import re
import sqlite3
import sys
import time
import unicodedata
import warnings
from datetime import datetime, timezone
from pathlib import Path

warnings.filterwarnings("ignore", message=".*character detection dependency.*")
import requests  # noqa: E402
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
RAW_DIR = BASE_DIR / "data" / "raw"
SALES_CSV = RAW_DIR / "sales_raw.csv"
REFERENCE_DB = RAW_DIR / "bookworld_reference.db"
FINAL_DB = BASE_DIR / "data" / "bookworld_final.db"
SCHEMA_FILE = BASE_DIR / "schema_final.sql"
REJECTED_CSV = BASE_DIR / "data" / "rejected_rows.csv"

BOOKS_URL = "https://books.toscrape.com/"
FX_URLS = [  # URL principale puis URL de secours (même service Frankfurter)
    "https://api.frankfurter.dev/v1/latest?base=GBP&symbols=EUR",
    "https://api.frankfurter.app/latest?from=GBP&to=EUR",
]
HTTP_TIMEOUT = 15   # secondes
HTTP_RETRIES = 3

# Colonnes personnelles présentes dans le CSV brut, jamais conservées (RGPD)
PERSONAL_COLUMNS = ("customer_first_name", "customer_last_name")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("bookworld")

# Requêtes SQL (version lisible regroupée dans queries.sql)
SQL_COUNTRIES = """
    SELECT UPPER(TRIM(country_code)) AS country_code, TRIM(country_name) AS country_name,
           UPPER(TRIM(currency_code)) AS currency_code, region, is_active
    FROM countries ORDER BY country_code
"""
SQL_CHANNELS = """
    SELECT UPPER(TRIM(channel_code)) AS channel_code, channel_name, channel_group, is_active
    FROM channels WHERE channel_code IN ('WEB', 'APP', 'MKT')
"""


class PipelineError(Exception):
    """Erreur bloquante du pipeline (source indisponible, donnée inexploitable...)."""


# ---------------------------------------------------------------------------
# Utilitaires
# ---------------------------------------------------------------------------
def http_get(url: str) -> requests.Response:
    """GET avec timeout et quelques tentatives (back-off simple)."""
    last_error = None
    for attempt in range(1, HTTP_RETRIES + 1):
        try:
            response = requests.get(url, timeout=HTTP_TIMEOUT,
                                    headers={"User-Agent": "bookworld-pipeline/1.0"})
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            last_error = exc
            log.warning("Échec %s (tentative %d/%d) : %s", url, attempt, HTTP_RETRIES, exc)
            time.sleep(attempt)
    raise PipelineError(f"Impossible de joindre {url} : {last_error}")


def normalize_title(title: str) -> str:
    """Clé de rapprochement titre CSV <-> titre scrapé (casse, espaces, accents, entités HTML)."""
    title = html.unescape(title or "")
    title = unicodedata.normalize("NFKC", title)
    title = title.replace("’", "'")
    return re.sub(r"\s+", " ", title).strip().casefold()


def parse_date(value: str) -> str | None:
    """Accepte plusieurs formats courants et renvoie AAAA-MM-JJ (ou None)."""
    value = (value or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_price(text: str) -> float:
    """'Â£51.77' ou '£51.77' -> 51.77 (le 'Â' vient d'un mauvais décodage UTF-8)."""
    match = re.search(r"\d+(?:[.,]\d+)?", text or "")
    if not match:
        raise ValueError(f"Prix illisible : {text!r}")
    return float(match.group().replace(",", "."))


# ---------------------------------------------------------------------------
# 1. EXTRACTION
# ---------------------------------------------------------------------------
def extract_sales_csv(path: Path = SALES_CSV) -> list[dict]:
    if not path.exists():
        raise PipelineError(f"Fichier CSV introuvable : {path}")
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise PipelineError("Le CSV des ventes est vide.")
    log.info("CSV : %d lignes lues", len(rows))
    return rows


def extract_reference(path: Path = REFERENCE_DB) -> tuple[list[dict], list[dict]]:
    if not path.exists():
        raise PipelineError(f"Base SQLite introuvable : {path}")
    try:
        with sqlite3.connect(path) as con:
            con.row_factory = sqlite3.Row
            countries = [dict(r) for r in con.execute(SQL_COUNTRIES)]
            channels = [dict(r) for r in con.execute(SQL_CHANNELS)]
    except sqlite3.Error as exc:
        raise PipelineError(f"Lecture SQLite impossible : {exc}") from exc
    log.info("SQLite : %d pays, %d canaux", len(countries), len(channels))
    return countries, channels


def extract_books(url: str = BOOKS_URL) -> list[dict]:
    """Scrape la première page du catalogue uniquement (consigne)."""
    response = http_get(url)
    response.encoding = "utf-8"
    soup = BeautifulSoup(response.text, "html.parser")
    ratings = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}
    books = []
    for article in soup.select("article.product_pod"):
        link = article.select_one("h3 a")
        price = article.select_one("p.price_color")
        if link is None or price is None:
            log.warning("Bloc livre incomplet ignoré")
            continue
        rating_tag = article.select_one("p.star-rating")
        rating_word = next((c for c in (rating_tag.get("class", []) if rating_tag else []) if c in ratings), None)
        availability = article.select_one("p.availability")
        books.append({
            # l'attribut title contient le titre complet (le texte affiché est tronqué)
            "title": link.get("title", link.get_text()).strip(),
            "price_gbp": parse_price(price.get_text()),
            "availability": availability.get_text(strip=True) if availability else None,
            "rating": ratings.get(rating_word),
        })
    if not books:
        raise PipelineError("Aucun livre trouvé sur la page : structure du site modifiée ?")
    log.info("Scraping : %d livres récupérés", len(books))
    return books


def extract_exchange_rate() -> dict:
    """Taux GBP -> EUR via Frankfurter ; en cas d'échec, réutilise le dernier taux stocké."""
    for url in FX_URLS:
        try:
            data = http_get(url).json()
            rate = float(data["rates"]["EUR"])
            log.info("API change : 1 GBP = %s EUR (%s)", rate, data.get("date"))
            return {"rate_date": data.get("date"), "rate": rate, "source": url}
        except (PipelineError, KeyError, ValueError, TypeError) as exc:
            log.warning("Taux de change indisponible via %s : %s", url, exc)

    if FINAL_DB.exists():  # repli : dernier taux connu
        with sqlite3.connect(FINAL_DB) as con:
            row = con.execute(
                "SELECT rate_date, rate FROM exchange_rates "
                "WHERE base_currency='GBP' AND target_currency='EUR' ORDER BY rate_date DESC LIMIT 1"
            ).fetchone()
        if row:
            log.warning("Repli sur le dernier taux connu : %s (%s)", row[1], row[0])
            return {"rate_date": row[0], "rate": row[1], "source": "fallback:last_known_rate"}
    raise PipelineError("Aucun taux de change disponible (API injoignable et pas d'historique).")


# ---------------------------------------------------------------------------
# 2. NETTOYAGE ET STRUCTURATION
# ---------------------------------------------------------------------------
def clean_sales(raw_rows: list[dict]) -> tuple[list[dict], list[dict], dict[str, str]]:
    """Renvoie (ventes propres, lignes rejetées, correspondance book_id -> titre).

    - suppression immédiate des colonnes personnelles (RGPD)
    - normalisation des codes (espaces, majuscules) et des dates
    - contrôle des types et des bornes (quantité > 0, remise dans [0, 1[)
    - suppression des doublons sur order_id (on garde la première occurrence)
    """
    clean, rejected, seen = [], [], set()
    book_titles: dict[str, str] = {}

    for line_no, raw in enumerate(raw_rows, start=2):  # ligne 1 = en-tête
        row = {k.strip(): (v or "").strip() for k, v in raw.items() if k}
        for col in PERSONAL_COLUMNS:  # RGPD : minimisation dès l'entrée
            row.pop(col, None)

        def reject(reason: str) -> None:
            rejected.append({"line": line_no, "order_id": row.get("order_id", ""), "reason": reason})

        order_id = row.get("order_id", "").upper()
        if not order_id:
            reject("order_id manquant"); continue
        if order_id in seen:
            reject("doublon order_id"); continue

        order_date = parse_date(row.get("order_date", ""))
        if order_date is None:
            reject("date invalide"); continue

        try:
            quantity = int(float(row.get("quantity", "")))
            discount = float(row.get("discount_rate", "") or 0)
        except ValueError:
            reject("quantité ou remise non numérique"); continue
        if discount > 1:  # remise saisie en pourcentage (ex. 15 au lieu de 0.15)
            discount = discount / 100
        if quantity <= 0:
            reject("quantité <= 0"); continue
        if not 0 <= discount < 1:
            reject("remise hors bornes"); continue

        book_id = row.get("book_id", "").upper()
        country = row.get("country_code", "").upper()
        channel = row.get("channel_code", "").upper()
        if not book_id or len(country) != 2 or not channel:
            reject("code livre / pays / canal manquant"); continue

        if row.get("book_name") and book_id not in book_titles:
            book_titles[book_id] = row["book_name"]

        seen.add(order_id)
        clean.append({
            "order_id": order_id, "order_date": order_date, "book_id": book_id,
            "country_code": country, "channel_code": channel,
            "quantity": quantity, "discount_rate": discount,
        })

    log.info("Nettoyage : %d ventes valides, %d rejetées", len(clean), len(rejected))
    return clean, rejected, book_titles


def build_books(scraped: list[dict], book_titles: dict[str, str], rate: float) -> dict[str, dict]:
    """Associe chaque book_id du CSV au livre scrapé de même titre (le site n'a pas d'identifiant)."""
    by_title = {normalize_title(b["title"]): b for b in scraped}
    books = {}
    for book_id, title in book_titles.items():
        match = by_title.get(normalize_title(title))
        if match is None:
            log.warning("Livre %s (%r) introuvable sur la page 1 du site", book_id, title)
            continue
        books[book_id] = {
            "book_id": book_id, "title": match["title"],
            "price_gbp": match["price_gbp"], "price_eur": round(match["price_gbp"] * rate, 2),
            "availability": match["availability"], "rating": match["rating"],
        }
    log.info("Catalogue : %d/%d livres du CSV rapprochés d'un prix", len(books), len(book_titles))
    return books


def enrich_sales(sales, books, countries, channels, rate, rejected):
    """Ajoute prix et chiffre d'affaires ; écarte les ventes sans prix ou sans canal connu."""
    channel_codes = {c["channel_code"] for c in channels}
    enriched = []
    for s in sales:
        book = books.get(s["book_id"])
        if book is None:
            rejected.append({"line": "", "order_id": s["order_id"], "reason": "livre sans prix (non trouvé au scraping)"})
            continue
        if s["channel_code"] not in channel_codes:
            rejected.append({"line": "", "order_id": s["order_id"], "reason": "canal inconnu"})
            continue
        revenue_gbp = s["quantity"] * book["price_gbp"] * (1 - s["discount_rate"])
        enriched.append({**s,
                         "unit_price_gbp": book["price_gbp"],
                         "revenue_gbp": round(revenue_gbp, 2),
                         "revenue_eur": round(revenue_gbp * rate, 2)})

    known = {c["country_code"] for c in countries}
    unknown = sorted({s["country_code"] for s in enriched} - known)
    if unknown:
        log.warning("Pays absents du référentiel (conservés, nom 'Unknown') : %s", unknown)
    return enriched


def build_countries(countries: list[dict], sales: list[dict]) -> list[dict]:
    """Référentiel + pays vus dans les ventes mais absents du référentiel (in_reference = 0)."""
    result = {c["country_code"]: {**c, "in_reference": 1} for c in countries}
    for s in sales:
        code = s["country_code"]
        if code not in result:
            result[code] = {"country_code": code, "country_name": f"Unknown ({code})",
                            "currency_code": None, "region": None, "is_active": None, "in_reference": 0}
    return list(result.values())


# ---------------------------------------------------------------------------
# 3. AGRÉGATION — indicateur métier « ventes par pays »
# ---------------------------------------------------------------------------
def aggregate_by_country(sales, countries, fx) -> list[dict]:
    names = {c["country_code"]: c["country_name"] for c in countries}
    agg: dict[str, dict] = {}
    for s in sales:
        a = agg.setdefault(s["country_code"], {"orders": set(), "qty": 0, "gbp": 0.0})
        a["orders"].add(s["order_id"])
        a["qty"] += s["quantity"]
        a["gbp"] += s["quantity"] * s["unit_price_gbp"] * (1 - s["discount_rate"])
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = [{
        "country_code": code,
        "country_name": names[code],
        "total_orders": len(a["orders"]),
        "total_quantity": a["qty"],
        "total_revenue_gbp": round(a["gbp"], 2),
        "total_revenue_eur": round(a["gbp"] * fx["rate"], 2),
        "gbp_eur_rate": fx["rate"],
        "rate_date": fx["rate_date"],
        "updated_at": now,
    } for code, a in agg.items()]
    rows.sort(key=lambda r: r["total_revenue_eur"], reverse=True)
    log.info("Agrégation : %d pays", len(rows))
    return rows


# ---------------------------------------------------------------------------
# 4. STOCKAGE
# ---------------------------------------------------------------------------
def insert_many(con: sqlite3.Connection, table: str, rows: list[dict], columns: list[str]) -> None:
    placeholders = ", ".join("?" for _ in columns)
    con.executemany(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
        [tuple(r[c] for c in columns) for r in rows],
    )


def load_final_db(countries, channels, books, fx, sales, summary) -> None:
    FINAL_DB.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = FINAL_DB.with_suffix(".tmp")  # écriture dans un fichier temporaire puis remplacement
    tmp_db.unlink(missing_ok=True)
    con = sqlite3.connect(tmp_db)
    try:
        con.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
        insert_many(con, "countries", countries,
                    ["country_code", "country_name", "currency_code", "region", "is_active", "in_reference"])
        insert_many(con, "channels", channels, ["channel_code", "channel_name", "channel_group"])
        insert_many(con, "books", list(books.values()),
                    ["book_id", "title", "price_gbp", "price_eur", "availability", "rating"])
        insert_many(con, "exchange_rates",
                    [{**fx, "base_currency": "GBP", "target_currency": "EUR"}],
                    ["rate_date", "base_currency", "target_currency", "rate", "source"])
        insert_many(con, "sales", sales,
                    ["order_id", "order_date", "book_id", "country_code", "channel_code",
                     "quantity", "discount_rate", "unit_price_gbp", "revenue_gbp", "revenue_eur"])
        insert_many(con, "sales_by_country", summary,
                    ["country_code", "country_name", "total_orders", "total_quantity",
                     "total_revenue_gbp", "total_revenue_eur", "gbp_eur_rate", "rate_date", "updated_at"])
        con.commit()
    except sqlite3.Error:
        con.close()
        tmp_db.unlink(missing_ok=True)
        raise
    con.close()
    tmp_db.replace(FINAL_DB)
    log.info("Base finale écrite : %s", FINAL_DB)


def write_rejected(rejected: list[dict]) -> None:
    REJECTED_CSV.parent.mkdir(parents=True, exist_ok=True)
    with REJECTED_CSV.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["line", "order_id", "reason"])
        writer.writeheader()
        writer.writerows(rejected)


# ---------------------------------------------------------------------------
# Point d'entrée
# ---------------------------------------------------------------------------
def run() -> None:
    log.info("=== Démarrage du pipeline BookWorld ===")
    # 1. Extraction
    raw_sales = extract_sales_csv()
    countries, channels = extract_reference()
    scraped_books = extract_books()
    fx = extract_exchange_rate()
    # 2. Nettoyage / enrichissement
    sales, rejected, book_titles = clean_sales(raw_sales)
    books = build_books(scraped_books, book_titles, fx["rate"])
    sales = enrich_sales(sales, books, countries, channels, fx["rate"], rejected)
    countries = build_countries(countries, sales)
    # 3. Agrégation
    summary = aggregate_by_country(sales, countries, fx)
    # 4. Stockage
    load_final_db(countries, channels, books, fx, sales, summary)
    write_rejected(rejected)

    log.info("=== Terminé : %d ventes chargées, %d rejetées ===", len(sales), len(rejected))
    print(f"\n{'Pays':<22}{'Cmd':>5}{'Qté':>6}{'CA GBP':>12}{'CA EUR':>12}")
    for r in summary:
        print(f"{r['country_name']:<22}{r['total_orders']:>5}{r['total_quantity']:>6}"
              f"{r['total_revenue_gbp']:>12.2f}{r['total_revenue_eur']:>12.2f}")


if __name__ == "__main__":
    try:
        run()
    except PipelineError as exc:
        log.error("Pipeline interrompu : %s", exc)
        sys.exit(1)
