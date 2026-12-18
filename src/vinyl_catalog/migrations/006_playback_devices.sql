BEGIN IMMEDIATE;

CREATE TABLE playback_device (
    device_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    room_name TEXT,
    home_assistant_entity_id TEXT,
    music_assistant_player_id TEXT,
    discovery_source TEXT NOT NULL DEFAULT 'manual'
        CHECK (discovery_source IN ('manual', 'home_assistant', 'music_assistant')),
    discovered INTEGER NOT NULL DEFAULT 1
        CHECK (discovered IN (0, 1)),
    home_assistant_paired INTEGER NOT NULL DEFAULT 0
        CHECK (home_assistant_paired IN (0, 1)),
    music_assistant_paired INTEGER NOT NULL DEFAULT 0
        CHECK (music_assistant_paired IN (0, 1)),
    enabled INTEGER NOT NULL DEFAULT 1
        CHECK (enabled IN (0, 1)),
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (home_assistant_entity_id),
    UNIQUE (music_assistant_player_id)
);

UPDATE catalog SET schema_version = 6;
PRAGMA user_version = 6;

COMMIT;
