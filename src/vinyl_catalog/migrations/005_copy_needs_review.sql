BEGIN IMMEDIATE;

ALTER TABLE copy
    ADD COLUMN needs_review INTEGER NOT NULL DEFAULT 0
    CHECK (needs_review IN (0, 1));

UPDATE catalog SET schema_version = 5;
PRAGMA user_version = 5;

COMMIT;
