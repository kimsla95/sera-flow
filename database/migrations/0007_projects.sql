-- 업무 추가 화면의 관련 프로젝트 목록. 이미 업무에 적힌 이름은 한 번씩 가져온다.
CREATE TABLE IF NOT EXISTS projects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

INSERT OR IGNORE INTO projects(name, sort_order, created_at)
SELECT MIN(TRIM(project_name)), 0, '2026-01-01T00:00:00+09:00'
FROM tasks
WHERE project_name IS NOT NULL AND TRIM(project_name) <> ''
GROUP BY LOWER(TRIM(project_name));

UPDATE projects SET sort_order = id WHERE sort_order = 0;
