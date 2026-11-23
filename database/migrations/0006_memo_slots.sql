-- 메모 칸 개수 제한(1~3)을 풀어 칸을 추가할 수 있게 한다. 기존 내용은 그대로 둔다.
CREATE TABLE edge_memos_new (
    slot        INTEGER PRIMARY KEY,
    body        TEXT NOT NULL DEFAULT '',
    updated_at  TEXT NOT NULL
);

INSERT INTO edge_memos_new(slot, body, updated_at)
SELECT slot, body, updated_at FROM edge_memos;

DROP TABLE edge_memos;
ALTER TABLE edge_memos_new RENAME TO edge_memos;
