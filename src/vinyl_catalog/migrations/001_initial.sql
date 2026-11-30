BEGIN IMMEDIATE;

CREATE TABLE catalog (
    catalog_id TEXT PRIMARY KEY NOT NULL,
    catalog_name TEXT NOT NULL,
    schema_version INTEGER NOT NULL
        CHECK (typeof(schema_version) = 'integer' AND schema_version > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE artist (
    artist_id TEXT PRIMARY KEY NOT NULL,
    canonical_name TEXT NOT NULL,
    sort_name TEXT,
    artist_type TEXT NOT NULL,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX idx_artist_canonical_name
    ON artist (canonical_name);

CREATE TABLE artist_alias (
    artist_alias_id TEXT PRIMARY KEY NOT NULL,
    artist_id TEXT NOT NULL,
    alias_name TEXT NOT NULL,
    UNIQUE (artist_id, alias_name),
    FOREIGN KEY (artist_id) REFERENCES artist (artist_id) ON DELETE RESTRICT
);

CREATE TABLE album (
    album_id TEXT PRIMARY KEY NOT NULL,
    title TEXT NOT NULL
);

CREATE TABLE album_artist (
    album_artist_id TEXT PRIMARY KEY NOT NULL,
    album_id TEXT NOT NULL,
    artist_id TEXT NOT NULL,
    role TEXT,
    credited_name TEXT,
    position INTEGER NOT NULL
        CHECK (typeof(position) = 'integer' AND position > 0),
    UNIQUE (album_id, artist_id),
    UNIQUE (album_id, position),
    FOREIGN KEY (album_id) REFERENCES album (album_id) ON DELETE RESTRICT,
    FOREIGN KEY (artist_id) REFERENCES artist (artist_id) ON DELETE RESTRICT
);

CREATE INDEX idx_album_artist_artist_id
    ON album_artist (artist_id);

CREATE TABLE release (
    release_id TEXT PRIMARY KEY NOT NULL,
    album_id TEXT NOT NULL,
    release_description TEXT,
    FOREIGN KEY (album_id) REFERENCES album (album_id) ON DELETE RESTRICT
);

CREATE INDEX idx_release_album_id
    ON release (album_id);

CREATE TABLE location (
    location_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL UNIQUE,
    location_type TEXT NOT NULL,
    description TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE copy (
    copy_id TEXT PRIMARY KEY NOT NULL,
    vinyl_id TEXT NOT NULL UNIQUE
        CHECK (vinyl_id GLOB 'VINYL-[0-9][0-9][0-9][0-9]'),
    release_id TEXT NOT NULL,
    media_grade TEXT
        CHECK (media_grade IS NULL OR media_grade IN ('M', 'NM', 'VG+', 'VG', 'G+', 'G', 'F', 'P')),
    sleeve_grade TEXT
        CHECK (sleeve_grade IS NULL OR sleeve_grade IN ('M', 'NM', 'VG+', 'VG', 'G+', 'G', 'F', 'P')),
    media_condition_notes TEXT,
    sleeve_condition_notes TEXT,
    sealed INTEGER NOT NULL CHECK (sealed IN (0, 1)),
    playable_status TEXT NOT NULL
        CHECK (playable_status IN ('playable', 'sealed', 'do_not_play', 'damaged', 'unknown')),
    location_id TEXT,
    loaned_to TEXT,
    loaned_at TEXT,
    loan_notes TEXT,
    FOREIGN KEY (release_id) REFERENCES release (release_id) ON DELETE RESTRICT,
    FOREIGN KEY (location_id) REFERENCES location (location_id) ON DELETE RESTRICT
);

CREATE INDEX idx_copy_release_id
    ON copy (release_id);

CREATE INDEX idx_copy_location_id
    ON copy (location_id);

CREATE TABLE vinyl_id_sequence (
    sequence_key TEXT PRIMARY KEY NOT NULL
        CHECK (sequence_key = 'copy_vinyl'),
    last_allocated INTEGER NOT NULL
        CHECK (typeof(last_allocated) = 'integer' AND last_allocated >= 0)
);

CREATE TABLE disc (
    disc_id TEXT PRIMARY KEY NOT NULL,
    release_id TEXT NOT NULL,
    disc_number INTEGER NOT NULL
        CHECK (typeof(disc_number) = 'integer' AND disc_number > 0),
    UNIQUE (release_id, disc_number),
    FOREIGN KEY (release_id) REFERENCES release (release_id) ON DELETE RESTRICT
);

CREATE TABLE side (
    side_id TEXT PRIMARY KEY NOT NULL,
    disc_id TEXT NOT NULL,
    side_label TEXT NOT NULL,
    position INTEGER NOT NULL
        CHECK (typeof(position) = 'integer' AND position > 0),
    UNIQUE (disc_id, position),
    FOREIGN KEY (disc_id) REFERENCES disc (disc_id) ON DELETE RESTRICT
);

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
    UNIQUE (side_id, position),
    FOREIGN KEY (side_id) REFERENCES side (side_id) ON DELETE RESTRICT
);

CREATE TABLE track_artist (
    track_artist_id TEXT PRIMARY KEY NOT NULL,
    track_id TEXT NOT NULL,
    artist_id TEXT NOT NULL,
    role TEXT,
    credited_name TEXT,
    position INTEGER NOT NULL
        CHECK (typeof(position) = 'integer' AND position > 0),
    UNIQUE (track_id, artist_id),
    UNIQUE (track_id, position),
    FOREIGN KEY (track_id) REFERENCES track (track_id) ON DELETE RESTRICT,
    FOREIGN KEY (artist_id) REFERENCES artist (artist_id) ON DELETE RESTRICT
);

CREATE INDEX idx_track_artist_artist_id
    ON track_artist (artist_id);

CREATE TABLE identifier (
    identifier_id TEXT PRIMARY KEY NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    identifier_type TEXT NOT NULL,
    value TEXT NOT NULL,
    source TEXT NOT NULL,
    notes TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX idx_identifier_entity
    ON identifier (entity_type, entity_id);

CREATE INDEX idx_identifier_value
    ON identifier (identifier_type, value);

CREATE TABLE image (
    image_id TEXT PRIMARY KEY NOT NULL,
    album_id TEXT,
    copy_id TEXT,
    local_file_ref TEXT,
    external_url TEXT,
    is_primary INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0, 1)),
    CHECK (
        (album_id IS NOT NULL AND copy_id IS NULL)
        OR (album_id IS NULL AND copy_id IS NOT NULL)
    ),
    CHECK (local_file_ref IS NOT NULL OR external_url IS NOT NULL),
    FOREIGN KEY (album_id) REFERENCES album (album_id) ON DELETE RESTRICT,
    FOREIGN KEY (copy_id) REFERENCES copy (copy_id) ON DELETE RESTRICT
);

CREATE INDEX idx_image_album_id
    ON image (album_id);

CREATE INDEX idx_image_copy_id
    ON image (copy_id);

CREATE UNIQUE INDEX idx_image_album_primary
    ON image (album_id)
    WHERE album_id IS NOT NULL AND is_primary = 1;

CREATE UNIQUE INDEX idx_image_copy_primary
    ON image (copy_id)
    WHERE copy_id IS NOT NULL AND is_primary = 1;

CREATE TABLE audio_reference (
    audio_reference_id TEXT PRIMARY KEY NOT NULL,
    track_id TEXT NOT NULL,
    copy_id TEXT,
    storage_backend TEXT NOT NULL DEFAULT 'local',
    sample_ref TEXT,
    fingerprint_ref TEXT,
    CHECK (sample_ref IS NOT NULL OR fingerprint_ref IS NOT NULL),
    FOREIGN KEY (track_id) REFERENCES track (track_id) ON DELETE RESTRICT,
    FOREIGN KEY (copy_id) REFERENCES copy (copy_id) ON DELETE SET NULL
);

CREATE INDEX idx_audio_reference_track_id
    ON audio_reference (track_id);

CREATE INDEX idx_audio_reference_copy_id
    ON audio_reference (copy_id);

CREATE TABLE identification_event (
    identification_event_id TEXT PRIMARY KEY NOT NULL,
    provider TEXT NOT NULL,
    attempted_at TEXT NOT NULL,
    notes TEXT
);

CREATE INDEX idx_identification_event_attempted_at
    ON identification_event (attempted_at);

CREATE TABLE identification_candidate (
    identification_candidate_id TEXT PRIMARY KEY NOT NULL,
    identification_event_id TEXT NOT NULL,
    candidate_summary TEXT NOT NULL,
    entity_type TEXT,
    entity_id TEXT,
    provider_confidence REAL,
    normalized_confidence REAL
        CHECK (normalized_confidence IS NULL OR normalized_confidence BETWEEN 0.0 AND 1.0),
    CHECK (
        (entity_type IS NULL AND entity_id IS NULL)
        OR (entity_type IS NOT NULL AND entity_id IS NOT NULL)
    ),
    FOREIGN KEY (identification_event_id)
        REFERENCES identification_event (identification_event_id) ON DELETE RESTRICT
);

CREATE INDEX idx_identification_candidate_event_id
    ON identification_candidate (identification_event_id);
