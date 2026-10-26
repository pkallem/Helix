DROP VIEW IF EXISTS yearly;
CREATE VIEW yearly AS SELECT year, sum(kilos) AS kilos FROM harvests GROUP BY year;
