BEGIN IMMEDIATE;

ALTER TABLE playback_device ADD COLUMN queue_state TEXT;

UPDATE catalog SET schema_version = 8;
PRAGMA user_version = 8;

COMMIT;
