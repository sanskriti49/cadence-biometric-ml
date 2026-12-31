BEGIN;

-- Notes are encrypted with BBA_PROFILE_KEY. The API moves older plain text into ciphertext when it starts,
-- because the database never sees the key. A row with text in note has not been moved yet.
ALTER TABLE browser_workspace_notes ADD COLUMN IF NOT EXISTS ciphertext BYTEA;
ALTER TABLE browser_workspace_notes ALTER COLUMN note DROP NOT NULL;
ALTER TABLE browser_workspace_notes DROP CONSTRAINT IF EXISTS browser_workspace_notes_present;
ALTER TABLE browser_workspace_notes ADD CONSTRAINT browser_workspace_notes_present
    CHECK (note IS NOT NULL OR ciphertext IS NOT NULL);

COMMIT;
