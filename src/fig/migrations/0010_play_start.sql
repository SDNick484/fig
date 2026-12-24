-- When the sound of each play first moved, in Unix seconds. NULL for plays from before.
ALTER TABLE plays ADD COLUMN started_at INTEGER;
