-- =====================================================================
-- queries.sql — Requêtes d'extraction sur la base de référence SQLite
-- Base source : data/raw/bookworld_reference.db
-- Ces requêtes sont celles exécutées par pipeline.py (fonction extract_reference).
-- =====================================================================


-- ---------------------------------------------------------------------
-- Q1. Référentiel pays (requête utile à l'enrichissement)
-- Fournit le nom du pays, la devise et la région, pour enrichir les
-- ventes du CSV qui ne contiennent qu'un code pays (country_code).
-- On garde aussi les pays inactifs : une vente passée dans un pays
-- désactivé depuis reste une vente réelle à comptabiliser.
-- ---------------------------------------------------------------------
SELECT
    UPPER(TRIM(country_code)) AS country_code,
    TRIM(country_name)        AS country_name,
    UPPER(TRIM(currency_code)) AS currency_code,
    region,
    is_active
FROM countries
ORDER BY country_code;


-- ---------------------------------------------------------------------
-- Q2. Référentiel canaux de vente (requête avec filtre)
-- On ne retient que les canaux présents dans le CSV des ventes et
-- uniquement les colonnes utiles (le coût d'acquisition n'est pas
-- nécessaire à l'indicateur « ventes par pays »).
-- ---------------------------------------------------------------------
SELECT
    UPPER(TRIM(channel_code)) AS channel_code,
    channel_name,
    channel_group,
    is_active
FROM channels
WHERE channel_code IN ('WEB', 'APP', 'MKT');


-- ---------------------------------------------------------------------
-- Q3. Pays actifs d'une région donnée (requête avec filtre)
-- Exemple d'usage : contrôle qualité — lister les pays actifs en Europe
-- pour vérifier la couverture du référentiel.
-- ---------------------------------------------------------------------
SELECT
    country_code,
    country_name,
    vat_rate
FROM countries
WHERE is_active = 1
  AND region = 'Europe'
ORDER BY country_name;


-- ---------------------------------------------------------------------
-- Q4. Requête de contrôle sur la base FINALE (data/bookworld_final.db)
-- Vérifie que l'agrégation est cohérente avec la table de détail.
-- ---------------------------------------------------------------------
SELECT
    s.country_code,
    COUNT(DISTINCT s.order_id)  AS total_orders,
    SUM(s.quantity)             AS total_quantity,
    ROUND(SUM(s.revenue_gbp), 2) AS total_revenue_gbp,
    ROUND(SUM(s.revenue_eur), 2) AS total_revenue_eur
FROM sales s
GROUP BY s.country_code
ORDER BY total_revenue_eur DESC;
