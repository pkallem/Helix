DROP VIEW IF EXISTS living;
CREATE VIEW living AS SELECT id, name, yard FROM hives WHERE dead = 0;
