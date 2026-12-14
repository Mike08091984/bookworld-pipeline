-- =====================================================================
-- schema_final.sql — Structure de la base finale BookWorld
-- Base cible : data/bookworld_final.db (SQLite), alimentée par pipeline.py
--
-- RGPD : aucune table ne contient de nom ni de prénom de client.
-- Les colonnes customer_first_name / customer_last_name du CSV brut sont
-- supprimées pendant le nettoyage et ne sont jamais écrites ici
-- (principe de minimisation, art. 5.1.c du RGPD).
-- =====================================================================

PRAGMA foreign_keys = ON;

DROP TABLE IF EXISTS sales_by_country;
DROP TABLE IF EXISTS sales;
DROP TABLE IF EXISTS books;
DROP TABLE IF EXISTS channels;
DROP TABLE IF EXISTS countries;
DROP TABLE IF EXISTS exchange_rates;

-- Pays (issu du référentiel SQLite + pays rencontrés dans les ventes)
CREATE TABLE countries (
    country_code   TEXT PRIMARY KEY CHECK (length(country_code) = 2),
    country_name   TEXT NOT NULL,
    currency_code  TEXT,
    region         TEXT,
    is_active      INTEGER CHECK (is_active IN (0, 1)),
    in_reference   INTEGER NOT NULL CHECK (in_reference IN (0, 1))  -- 0 = absent du référentiel source
);

-- Canaux de vente
CREATE TABLE channels (
    channel_code   TEXT PRIMARY KEY,
    channel_name   TEXT NOT NULL,
    channel_group  TEXT
);

-- Catalogue de livres (scraping books.toscrape.com, page 1)
CREATE TABLE books (
    book_id        TEXT PRIMARY KEY,
    title          TEXT NOT NULL,
    price_gbp      REAL NOT NULL CHECK (price_gbp >= 0),
    price_eur      REAL NOT NULL CHECK (price_eur >= 0),
    availability   TEXT,
    rating         INTEGER CHECK (rating BETWEEN 1 AND 5)
);

-- Taux de change utilisés (API Frankfurter) — traçabilité du calcul en EUR
CREATE TABLE exchange_rates (
    rate_date      TEXT NOT NULL,
    base_currency  TEXT NOT NULL,
    target_currency TEXT NOT NULL,
    rate           REAL NOT NULL CHECK (rate > 0),
    source         TEXT NOT NULL,
    PRIMARY KEY (rate_date, base_currency, target_currency)
);

-- Ventes nettoyées et enrichies (une ligne = une commande), SANS donnée personnelle
CREATE TABLE sales (
    order_id       TEXT PRIMARY KEY,
    order_date     TEXT NOT NULL,                         -- format ISO AAAA-MM-JJ
    book_id        TEXT NOT NULL REFERENCES books(book_id),
    country_code   TEXT NOT NULL REFERENCES countries(country_code),
    channel_code   TEXT NOT NULL REFERENCES channels(channel_code),
    quantity       INTEGER NOT NULL CHECK (quantity > 0),
    discount_rate  REAL NOT NULL CHECK (discount_rate >= 0 AND discount_rate < 1),
    unit_price_gbp REAL NOT NULL,
    revenue_gbp    REAL NOT NULL,                         -- quantity * unit_price_gbp * (1 - discount_rate)
    revenue_eur    REAL NOT NULL
);

-- Indicateur métier : ventes agrégées par pays
CREATE TABLE sales_by_country (
    country_code      TEXT PRIMARY KEY REFERENCES countries(country_code),
    country_name      TEXT NOT NULL,
    total_orders      INTEGER NOT NULL,
    total_quantity    INTEGER NOT NULL,
    total_revenue_gbp REAL NOT NULL,
    total_revenue_eur REAL NOT NULL,
    gbp_eur_rate      REAL NOT NULL,
    rate_date         TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE INDEX idx_sales_country ON sales(country_code);
CREATE INDEX idx_sales_book ON sales(book_id);
