BEGIN;

-- Set when someone who lost their phone and backup codes asks for the app to be taken off.
-- The app stops counting at this moment, with no job needed to make it happen. NULL means nobody asked.
ALTER TABLE user_authenticators ADD COLUMN IF NOT EXISTS removal_at TIMESTAMPTZ;

COMMIT;
