PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS app_migrations (
    name TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY,
    first_name TEXT NOT NULL,
    first_key TEXT NOT NULL,
    surname TEXT NOT NULL DEFAULT '',
    surname_key TEXT NOT NULL DEFAULT '',
    password_salt TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL DEFAULT '',
    must_change_password INTEGER NOT NULL DEFAULT 1 CHECK (must_change_password IN (0,1)),
    is_admin INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0,1)),
    UNIQUE (first_key, surname_key)
);

CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY,
    display_name TEXT NOT NULL,
    name_key TEXT UNIQUE NOT NULL,
    social_url TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS profile_ratings (
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    entry_id INTEGER NOT NULL REFERENCES entries(id),
    score INTEGER CHECK (score IS NULL OR score IN (0,1,2,3,4,5,6,7,8,9,10,20)),
    PRIMARY KEY (profile_id, entry_id)
);

CREATE TABLE IF NOT EXISTS entry_reviews (
    reviewer_id INTEGER NOT NULL REFERENCES profiles(id),
    entry_id INTEGER NOT NULL REFERENCES entries(id),
    score INTEGER NOT NULL CHECK (score IN (0,1,2,3,4,5,6,7,8,9,10,20)),
    PRIMARY KEY (reviewer_id, entry_id)
);

CREATE TABLE IF NOT EXISTS entry_comments (
    reviewer_id INTEGER NOT NULL REFERENCES profiles(id),
    entry_id INTEGER NOT NULL REFERENCES entries(id),
    comment TEXT NOT NULL CHECK (length(trim(comment)) BETWEEN 1 AND 300),
    PRIMARY KEY (reviewer_id, entry_id)
);

CREATE TABLE IF NOT EXISTS profile_photos (
    profile_id INTEGER NOT NULL,
    entry_id INTEGER NOT NULL,
    image BLOB NOT NULL,
    PRIMARY KEY (profile_id, entry_id),
    FOREIGN KEY (profile_id, entry_id) REFERENCES profile_ratings ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    profile_id INTEGER NOT NULL REFERENCES profiles
);
CREATE TABLE IF NOT EXISTS site_sessions (
    token_hash TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ballots (
    id INTEGER PRIMARY KEY,
    entry_id INTEGER NOT NULL REFERENCES entries,
    status TEXT NOT NULL DEFAULT 'Abierta'
);
CREATE UNIQUE INDEX IF NOT EXISTS single_open ON ballots(status) WHERE status='Abierta';
CREATE TABLE IF NOT EXISTS voters (
    ballot_id INTEGER NOT NULL REFERENCES ballots,
    profile_id INTEGER NOT NULL REFERENCES profiles,
    choice INTEGER CHECK(choice IN (0,1)),
    PRIMARY KEY(ballot_id,profile_id)
);
CREATE TABLE IF NOT EXISTS memorable_photos (
    id INTEGER PRIMARY KEY,
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    caption TEXT NOT NULL DEFAULT '',
    image BLOB NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS top_entries (
    id INTEGER PRIMARY KEY,
    category TEXT NOT NULL CHECK (category IN ('perolas','potorro')),
    entry_id INTEGER NOT NULL REFERENCES entries(id),
    added_by INTEGER REFERENCES profiles(id),
    UNIQUE (category, entry_id)
);

CREATE TABLE IF NOT EXISTS top_votes (
    top_id INTEGER NOT NULL REFERENCES top_entries(id),
    voter_id INTEGER NOT NULL REFERENCES profiles(id),
    score INTEGER NOT NULL CHECK (score BETWEEN 1 AND 10),
    PRIMARY KEY (top_id, voter_id)
);

CREATE TABLE IF NOT EXISTS top_photos (
    top_id INTEGER PRIMARY KEY REFERENCES top_entries(id),
    image BLOB NOT NULL
);
