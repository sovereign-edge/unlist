-- Replies are found by position, not by the read flag, so reading a reply in the mail
-- app first no longer hides it from unlist, and unlist no longer marks anything read.
CREATE TABLE IF NOT EXISTS mailbox_cursors (
    scope TEXT PRIMARY KEY,          -- server/user/folder/UIDVALIDITY
    last_uid INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);

-- The Message-ID each request went out with, so a reply that names it in In-Reply-To or
-- References is tied to the request even when the tag was dropped from the subject.
ALTER TABLE requests ADD COLUMN message_id TEXT;
CREATE INDEX IF NOT EXISTS idx_requests_message_id ON requests(message_id);
