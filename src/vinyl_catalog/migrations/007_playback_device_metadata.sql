BEGIN IMMEDIATE;

ALTER TABLE playback_device ADD COLUMN device_type TEXT;
ALTER TABLE playback_device ADD COLUMN manufacturer TEXT;
ALTER TABLE playback_device ADD COLUMN model TEXT;

UPDATE catalog SET schema_version = 7;
PRAGMA user_version = 7;

COMMIT;
