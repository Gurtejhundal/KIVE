CREATE TABLE scopes (
    id INTEGER PRIMARY KEY,
    workspace TEXT NOT NULL,
    branch TEXT NOT NULL,
    verifier TEXT NOT NULL,
    UNIQUE(workspace, branch, verifier)
);

-- The serialized index contains spans, normalized operations and reference names.
-- Source excerpts are always sliced from the current file.
CREATE TABLE files (
    scope INTEGER NOT NULL REFERENCES scopes ON DELETE CASCADE,
    module TEXT NOT NULL,
    digest TEXT NOT NULL,
    analysis BLOB NOT NULL,
    checksum TEXT NOT NULL,
    PRIMARY KEY(scope, module)
);

CREATE TABLE facts (
    scope INTEGER NOT NULL REFERENCES scopes ON DELETE CASCADE,
    module TEXT NOT NULL,
    symbol TEXT NOT NULL,
    signature TEXT NOT NULL,
    value INTEGER NOT NULL,
    checksum TEXT NOT NULL,
    dirty INTEGER NOT NULL CHECK(dirty IN (0,1)),
    PRIMARY KEY(scope, symbol)
);
CREATE INDEX by_module ON facts(scope, module);

CREATE TABLE edges (
    scope INTEGER NOT NULL,
    input TEXT NOT NULL,
    consumer TEXT NOT NULL,
    slot INTEGER NOT NULL,
    PRIMARY KEY(scope, consumer, slot),
    FOREIGN KEY(scope, consumer) REFERENCES facts(scope, symbol) ON DELETE CASCADE
);
CREATE INDEX by_input ON edges(scope, input);
