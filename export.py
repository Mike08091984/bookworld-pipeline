"""
export.py — Jeux de données pour la visualisation (Excel, Power BI, Tableau, Python...).

Lit la base finale produite par pipeline.py (data/bookworld_final.db) et génère :
  data/exports/*.csv                  un fichier par jeu de données (UTF-8, séparateur virgule)
  data/exports/bookworld_datasets.xlsx  les mêmes jeux, un onglet chacun + un onglet « Lisez-moi »
  docs/dashboard.html                 tableau de bord interactif (s'ouvre dans le navigateur)

Aucune donnée personnelle : les noms et prénoms ne sont pas dans la base finale.

Lancement :  python export.py      (après python pipeline.py)
"""

from __future__ import annotations

import csv
import json
import sqlite3
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
FINAL_DB = BASE_DIR / "data" / "bookworld_final.db"
EXPORT_DIR = BASE_DIR / "data" / "exports"
DASHBOARD = BASE_DIR / "docs" / "dashboard.html"
TEMPLATE = BASE_DIR / "docs" / "dashboard_template.html"

# Table de faits enrichie : une ligne = une commande, avec les libellés des dimensions
SQL_DETAIL = """
SELECT s.order_id, s.order_date, substr(s.order_date, 1, 7) AS year_month,
       s.country_code, c.country_name, c.region,
       s.channel_code, ch.channel_name, ch.channel_group,
       s.book_id, b.title, b.rating,
       s.quantity, s.discount_rate, s.unit_price_gbp, s.revenue_gbp, s.revenue_eur
FROM sales s
JOIN countries c ON c.country_code = s.country_code
JOIN channels ch ON ch.channel_code = s.channel_code
JOIN books b ON b.book_id = s.book_id
ORDER BY s.order_date, s.order_id
"""

AGG = """COUNT(DISTINCT s.order_id) AS total_orders, SUM(s.quantity) AS total_quantity,
         ROUND(SUM(s.revenue_gbp), 2) AS total_revenue_gbp, ROUND(SUM(s.revenue_eur), 2) AS total_revenue_eur,
         ROUND(SUM(s.revenue_eur) / COUNT(DISTINCT s.order_id), 2) AS avg_order_value_eur"""

DATASETS = {
    "sales_detail": (SQL_DETAIL, "Détail des ventes (1 ligne = 1 commande), enrichi des libellés pays, canal et livre"),
    "sales_by_country": ("""
        SELECT country_code, country_name, total_orders, total_quantity, total_revenue_gbp,
               total_revenue_eur, ROUND(total_revenue_eur / total_orders, 2) AS avg_order_value_eur,
               gbp_eur_rate, rate_date
        FROM sales_by_country ORDER BY total_revenue_eur DESC""",
        "Indicateur métier : ventes agrégées par pays"),
    "sales_by_month": (f"""
        SELECT substr(s.order_date, 1, 7) AS year_month, {AGG}
        FROM sales s GROUP BY year_month ORDER BY year_month""",
        "Évolution mensuelle des ventes"),
    "sales_by_channel": (f"""
        SELECT ch.channel_code, ch.channel_name, ch.channel_group, {AGG}
        FROM sales s JOIN channels ch ON ch.channel_code = s.channel_code
        GROUP BY ch.channel_code ORDER BY total_revenue_eur DESC""",
        "Ventes par canal de vente"),
    "sales_by_book": (f"""
        SELECT b.book_id, b.title, b.price_gbp, b.rating, {AGG}
        FROM sales s JOIN books b ON b.book_id = s.book_id
        GROUP BY b.book_id ORDER BY total_revenue_eur DESC""",
        "Ventes par livre"),
    "sales_by_country_channel": (f"""
        SELECT c.country_code, c.country_name, ch.channel_name, {AGG}
        FROM sales s
        JOIN countries c ON c.country_code = s.country_code
        JOIN channels ch ON ch.channel_code = s.channel_code
        GROUP BY c.country_code, ch.channel_code ORDER BY c.country_name, ch.channel_name""",
        "Croisement pays x canal (pour tableau croisé ou carte de chaleur)"),
}

COLUMN_DOC = {
    "order_id": "Identifiant de la commande",
    "order_date": "Date de la commande (AAAA-MM-JJ)",
    "year_month": "Mois de la commande (AAAA-MM)",
    "country_code": "Code pays ISO à 2 lettres",
    "country_name": "Nom du pays (« Unknown (NL) » = absent du référentiel)",
    "region": "Région du pays",
    "channel_code / channel_name": "Canal de vente (WEB = site, APP = application, MKT = marketplace)",
    "channel_group": "Owned (canal propre) ou Partner (canal partenaire)",
    "book_id / title": "Identifiant et titre du livre",
    "rating": "Note du livre sur le site (1 à 5)",
    "quantity / total_quantity": "Nombre d'exemplaires vendus",
    "discount_rate": "Remise appliquée (0,15 = 15 %)",
    "unit_price_gbp / price_gbp": "Prix unitaire en livres sterling (scraping)",
    "revenue_gbp / total_revenue_gbp": "Chiffre d'affaires en £ = quantité x prix x (1 - remise)",
    "revenue_eur / total_revenue_eur": "Chiffre d'affaires converti en € (taux API Frankfurter)",
    "total_orders": "Nombre de commandes",
    "avg_order_value_eur": "Panier moyen en € = CA € / nombre de commandes",
    "gbp_eur_rate / rate_date": "Taux de change utilisé et sa date",
}


def read(con: sqlite3.Connection, sql: str) -> tuple[list[str], list[tuple]]:
    cur = con.execute(sql)
    return [d[0] for d in cur.description], cur.fetchall()


def write_csv(name: str, headers: list[str], rows: list[tuple]) -> None:
    # utf-8-sig : les accents s'affichent correctement à l'ouverture dans Excel
    with (EXPORT_DIR / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)


def write_xlsx(tables: dict[str, tuple[list[str], list[tuple], str]]) -> None:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        print("openpyxl absent : export Excel ignoré (pip install openpyxl)")
        return
    wb = Workbook()
    readme = wb.active
    readme.title = "Lisez-moi"
    readme.append(["BookWorld — jeux de données pour la visualisation"])
    readme["A1"].font = Font(bold=True, size=14)
    readme.append(["Source : base finale du pipeline (data/bookworld_final.db). Aucune donnée personnelle."])
    readme.append([])
    readme.append(["Onglet", "Contenu", "Lignes"])
    for name, (_, rows, desc) in tables.items():
        readme.append([name, desc, len(rows)])
    readme.append([])
    readme.append(["Colonne", "Signification"])
    for col, doc in COLUMN_DOC.items():
        readme.append([col, doc])
    for row in readme.iter_rows():
        if row[0].value in ("Onglet", "Colonne"):
            for cell in row:
                cell.font = Font(bold=True)
    readme.column_dimensions["A"].width = 34
    readme.column_dimensions["B"].width = 90

    header_fill = PatternFill("solid", fgColor="1F3864")
    for name, (headers, rows, _) in tables.items():
        ws = wb.create_sheet(name[:31])
        ws.append(headers)
        for r in rows:
            ws.append(list(r))
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
        for i, h in enumerate(headers, start=1):
            width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:200]]) + 2
            ws.column_dimensions[get_column_letter(i)].width = min(width, 60)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
    wb.save(EXPORT_DIR / "bookworld_datasets.xlsx")


def write_dashboard(con: sqlite3.Connection) -> None:
    if not TEMPLATE.exists():
        print(f"Modèle introuvable ({TEMPLATE.name}) : tableau de bord ignoré")
        return
    headers, rows = read(con, SQL_DETAIL)
    rate, rate_date = con.execute("SELECT rate, rate_date FROM exchange_rates LIMIT 1").fetchone()
    payload = {
        "rows": [dict(zip(headers, r)) for r in rows],
        "rate": rate,
        "rate_date": rate_date,
    }
    data = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", data)
    DASHBOARD.write_text(html, encoding="utf-8")


def main() -> None:
    if not FINAL_DB.exists():
        sys.exit("Base finale absente : lancez d'abord `python pipeline.py`.")
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(FINAL_DB) as con:
        tables = {}
        for name, (sql, desc) in DATASETS.items():
            headers, rows = read(con, sql)
            write_csv(name, headers, rows)
            tables[name] = (headers, rows, desc)
            print(f"{name + '.csv':<32}{len(rows):>5} lignes")
        write_xlsx(tables)
        print("bookworld_datasets.xlsx         (tous les jeux, 1 onglet chacun)")
        write_dashboard(con)
        print(f"Tableau de bord : {DASHBOARD.relative_to(BASE_DIR)}")


if __name__ == "__main__":
    main()
