CREATE TABLE reminders (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,  -- ids are never reused
  user_id     INTEGER NOT NULL,
  channel_id  INTEGER,            -- NULL means deliver by DM
  guild_id    INTEGER,
  message     TEXT    NOT NULL,
  due_at      INTEGER NOT NULL,   -- Unix seconds, UTC
  created_at  INTEGER NOT NULL
);
CREATE INDEX idx_reminders_due ON reminders(due_at);
