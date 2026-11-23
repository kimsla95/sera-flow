-- 반복 루틴(매일/매주/매월)과 생성 이력.
-- recurrence: daily | weekly | monthly
-- weekday: 0=월요일 .. 6=일요일 (weekly)
-- month_day: 1~31 (monthly). 그 달에 없는 날짜는 만들지 않는다.
-- seed_key: 기본 루틴 식별자. 사용자가 수정하거나 지워도 다음 실행에서 기본값으로 덮어쓰지 않는다.

ALTER TABLE task_templates ADD COLUMN recurrence TEXT NOT NULL DEFAULT 'daily';
ALTER TABLE task_templates ADD COLUMN weekday INTEGER;
ALTER TABLE task_templates ADD COLUMN month_day INTEGER;
ALTER TABLE task_templates ADD COLUMN memo TEXT;
ALTER TABLE task_templates ADD COLUMN seed_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_task_templates_seed_key
    ON task_templates(seed_key) WHERE seed_key IS NOT NULL;

ALTER TABLE tasks ADD COLUMN routine_type TEXT;
ALTER TABLE tasks ADD COLUMN target_date TEXT;
ALTER TABLE tasks ADD COLUMN user_modified INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN is_removed INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS routine_generations (
    template_id  INTEGER NOT NULL REFERENCES task_templates(id) ON DELETE CASCADE,
    target_date  TEXT NOT NULL,
    task_id      INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (template_id, target_date)
);

UPDATE tasks
   SET routine_type = 'daily',
       target_date = work_date
 WHERE source_type = 'routine'
   AND template_id IS NOT NULL
   AND routine_type IS NULL;

INSERT OR IGNORE INTO routine_generations(template_id, target_date, task_id, created_at)
SELECT template_id, work_date, id, created_at
  FROM tasks
 WHERE template_id IS NOT NULL
   AND source_type = 'routine';
