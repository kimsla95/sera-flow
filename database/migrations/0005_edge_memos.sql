-- 화면 가장자리 메모 3칸. 기존 업무 메모(tasks.memo)와 별도다.
CREATE TABLE IF NOT EXISTS edge_memos (
    slot        INTEGER PRIMARY KEY CHECK (slot IN (1, 2, 3)),
    body        TEXT NOT NULL DEFAULT '',
    updated_at  TEXT NOT NULL
);

INSERT OR IGNORE INTO edge_memos(slot, body, updated_at) VALUES
    (1, '', '2026-01-01T00:00:00+09:00'),
    (2, '', '2026-01-01T00:00:00+09:00'),
    (3, '', '2026-01-01T00:00:00+09:00');
