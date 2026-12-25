-- What is set for the whole house, and not for one profile or one device. A setting that
-- nobody has changed has no row.
CREATE TABLE house_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL CHECK (json_valid(value))
);
