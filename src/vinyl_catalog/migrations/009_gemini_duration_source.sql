PRAGMA foreign_keys = OFF;
PRAGMA legacy_alter_table = ON;
BEGIN IMMEDIATE;

ALTER TABLE track RENAME TO track_before_gemini_timing;

CREATE TABLE track (
    track_id TEXT PRIMARY KEY NOT NULL,
    side_id TEXT NOT NULL,
    position INTEGER NOT NULL
        CHECK (typeof(position) = 'integer' AND position > 0),
    title TEXT NOT NULL,
    printed_duration_ms INTEGER
        CHECK (printed_duration_ms IS NULL OR (typeof(printed_duration_ms) = 'integer' AND printed_duration_ms >= 0)),
    catalog_duration_ms INTEGER
        CHECK (catalog_duration_ms IS NULL OR (typeof(catalog_duration_ms) = 'integer' AND catalog_duration_ms >= 0)),
    verified_duration_ms INTEGER
        CHECK (verified_duration_ms IS NULL OR (typeof(verified_duration_ms) = 'integer' AND verified_duration_ms >= 0)),
    transition_type TEXT
        CHECK (transition_type IS NULL OR transition_type IN (
            'standard_gap', 'short_gap', 'continuous', 'fade',
            'spoken', 'applause', 'unknown'
        )),
    transition_notes TEXT,
    catalog_duration_source TEXT
        CHECK (
            catalog_duration_source IS NULL
            OR catalog_duration_source IN ('discogs', 'musicbrainz', 'gemini_reviewed')
        ),
    UNIQUE (side_id, position),
    FOREIGN KEY (side_id) REFERENCES side (side_id) ON DELETE RESTRICT
);

INSERT INTO track (
    track_id, side_id, position, title, printed_duration_ms,
    catalog_duration_ms, verified_duration_ms, transition_type,
    transition_notes, catalog_duration_source
)
SELECT
    track_id, side_id, position, title, printed_duration_ms,
    catalog_duration_ms, verified_duration_ms, transition_type,
    transition_notes, catalog_duration_source
FROM track_before_gemini_timing;

DROP TABLE track_before_gemini_timing;

UPDATE catalog SET schema_version = 9;
PRAGMA user_version = 9;

COMMIT;
PRAGMA legacy_alter_table = OFF;
PRAGMA foreign_keys = ON;
