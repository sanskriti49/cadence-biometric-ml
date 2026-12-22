BEGIN;

CREATE TABLE IF NOT EXISTS dpop_proof_jtis (
    digest BYTEA PRIMARY KEY CHECK (length(digest) = 32),
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS dpop_proof_jtis_expiry ON dpop_proof_jtis (expires_at);

COMMIT;
