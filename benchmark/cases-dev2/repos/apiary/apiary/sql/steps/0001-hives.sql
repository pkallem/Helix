CREATE TABLE hives (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    yard TEXT NOT NULL,
    queen TEXT,                  -- number on the back of the queen
    split_from INTEGER,          -- the hive this colony came from
    dead INTEGER NOT NULL DEFAULT 0,
    colour TEXT NOT NULL DEFAULT 'white'
);
