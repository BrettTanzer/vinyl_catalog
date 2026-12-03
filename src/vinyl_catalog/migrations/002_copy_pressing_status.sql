BEGIN IMMEDIATE;

ALTER TABLE copy
    ADD COLUMN pressing_status TEXT NOT NULL DEFAULT 'unresolved'
    CHECK (pressing_status IN ('unresolved', 'probable', 'exact'));

ALTER TABLE copy
    ADD COLUMN discogs_release_id INTEGER
    CHECK (
        discogs_release_id IS NULL
        OR (typeof(discogs_release_id) = 'integer' AND discogs_release_id > 0)
    );

UPDATE catalog SET schema_version = 2;
PRAGMA user_version = 2;

COMMIT;
