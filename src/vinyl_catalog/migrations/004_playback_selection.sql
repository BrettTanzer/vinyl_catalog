BEGIN IMMEDIATE;

CREATE TABLE playback_selection (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    copy_id TEXT NOT NULL REFERENCES copy(copy_id) ON DELETE CASCADE
);

UPDATE catalog SET schema_version = 4;
PRAGMA user_version = 4;

COMMIT;
