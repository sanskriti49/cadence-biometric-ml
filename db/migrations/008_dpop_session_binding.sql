-- DPoP session binding (RFC 9449): replay protection for proof-of-possession proofs.
--
-- Access tokens now carry cnf.jkt and every authenticated request carries a
-- signed, single-use DPoP proof. A proof is identified by
-- SHA-256(key thumbprint || "." || jti). The primary key makes "first use wins"
-- atomic under concurrency. Rows are kept only until the proof's server nonce
-- has expired (a few minutes); the API purges expired rows in bounded batches
-- and scripts/prune_expired.py sweeps the rest.
--
-- Tokens issued before this migration have no cnf claim and are refused by the
-- API, so every existing session must sign in again. Nothing in the database
-- needs to change for that. Idempotent: safe to re-run on every start.
BEGIN;

CREATE TABLE IF NOT EXISTS dpop_proof_jtis (
    digest BYTEA PRIMARY KEY CHECK (length(digest) = 32),
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS dpop_proof_jtis_expiry ON dpop_proof_jtis (expires_at);

COMMIT;
