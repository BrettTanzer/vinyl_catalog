BEGIN IMMEDIATE;

ALTER TABLE track
    ADD COLUMN catalog_duration_source TEXT
    CHECK (
        catalog_duration_source IS NULL
        OR catalog_duration_source IN ('discogs', 'musicbrainz')
    );

UPDATE catalog SET schema_version = 3;
PRAGMA user_version = 3;

COMMIT;
