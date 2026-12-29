-- Workflow by sera 기본 스키마 (스키마 버전 1)
-- 시각 컬럼: ISO 8601 + KST 오프셋 문자열 (예: 2026-10-21T09:17:00+09:00)
-- 날짜 컬럼(work_date): YYYY-MM-DD
-- 불리언 컬럼: INTEGER 0/1
-- 이후 변경은 database/migrations/NNNN_*.sql 로만 추가한다.

-- 출퇴근 기록 (하루 1건)
CREATE TABLE IF NOT EXISTS work_sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    work_date   TEXT NOT NULL UNIQUE,
    clock_in    TEXT,
    clock_out   TEXT,
    notes       TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- 출근/퇴근 시각 수정 이력
CREATE TABLE IF NOT EXISTS work_session_logs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES work_sessions(id) ON DELETE CASCADE,
    action_type     TEXT NOT NULL,
    previous_value  TEXT,
    new_value       TEXT,
    reason          TEXT,
    log_time        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_work_session_logs_session ON work_session_logs(session_id);

-- 기본 루틴 템플릿
-- relative_start_offset: 시작 값(분). 의미는 start_mode 에 따른다.
-- start_mode 는 migration 0003 에서 추가. relative=출근 후 경과, fixed=0시 기준 시각.
-- category: routine | lunch | wrapup | focus
CREATE TABLE IF NOT EXISTS task_templates (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    task_name               TEXT NOT NULL,
    description             TEXT,
    duration_minutes        INTEGER NOT NULL CHECK (duration_minutes >= 0),
    relative_start_offset   INTEGER NOT NULL DEFAULT 0,
    priority                INTEGER NOT NULL DEFAULT 3 CHECK (priority BETWEEN 1 AND 5),
    category                TEXT NOT NULL DEFAULT 'routine',
    enabled                 INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    sort_order              INTEGER NOT NULL DEFAULT 0,
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL
);

-- 업무
-- status: planned(예정) | in_progress(진행 중) | done(완료) | on_hold(보류) | unassigned(미배정)
-- source_type: routine | google_calendar | manual | urgent
-- priority: 1(긴급) ~ 5(낮음)
CREATE TABLE IF NOT EXISTS tasks (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    work_date           TEXT NOT NULL,
    task_name           TEXT NOT NULL,
    description         TEXT,
    planned_start       TEXT,
    planned_end         TEXT,
    estimated_minutes   INTEGER NOT NULL DEFAULT 30 CHECK (estimated_minutes >= 0),
    actual_start        TEXT,
    actual_end          TEXT,
    completed_at        TEXT,
    deadline            TEXT,
    priority            INTEGER NOT NULL DEFAULT 3 CHECK (priority BETWEEN 1 AND 5),
    status              TEXT NOT NULL DEFAULT 'planned'
                        CHECK (status IN ('planned', 'in_progress', 'done', 'on_hold', 'unassigned')),
    actual_notes        TEXT,
    result_notes        TEXT,
    delay_reason        TEXT,
    memo                TEXT,
    project_name        TEXT,
    category            TEXT,
    source_type         TEXT NOT NULL DEFAULT 'manual'
                        CHECK (source_type IN ('routine', 'google_calendar', 'manual', 'urgent')),
    template_id         INTEGER REFERENCES task_templates(id) ON DELETE SET NULL,
    external_event_id   TEXT,
    is_time_locked      INTEGER NOT NULL DEFAULT 0 CHECK (is_time_locked IN (0, 1)),
    sort_order          INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_work_date ON tasks(work_date);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(work_date, status);
CREATE INDEX IF NOT EXISTS idx_tasks_external ON tasks(external_event_id);

-- 일정 엔진용 고정/차단 일정
-- block_type: meeting | lunch | blocked | all_day
CREATE TABLE IF NOT EXISTS schedule_blocks (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    work_date           TEXT NOT NULL,
    title               TEXT NOT NULL,
    start_time          TEXT NOT NULL,
    end_time            TEXT NOT NULL,
    block_type          TEXT NOT NULL DEFAULT 'meeting',
    source_type         TEXT NOT NULL DEFAULT 'manual',
    external_event_id   TEXT,
    is_all_day          INTEGER NOT NULL DEFAULT 0 CHECK (is_all_day IN (0, 1)),
    is_active           INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_schedule_blocks_date ON schedule_blocks(work_date, is_active);
CREATE INDEX IF NOT EXISTS idx_schedule_blocks_external ON schedule_blocks(external_event_id);

-- 업무 변경/수행 이력 (업무는 삭제하지 않으므로 RESTRICT)
CREATE TABLE IF NOT EXISTS task_logs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id         INTEGER NOT NULL REFERENCES tasks(id) ON DELETE RESTRICT,
    action_type     TEXT NOT NULL,
    previous_value  TEXT,
    new_value       TEXT,
    log_time        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_logs_task ON task_logs(task_id);

-- Google Calendar 동기화 데이터 (원본은 읽기 전용)
-- status: confirmed | tentative | cancelled
-- filter_passed: 참석자/수락 필터 통과 여부, filter_reason: 판정 사유
CREATE TABLE IF NOT EXISTS google_calendar_events (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    calendar_id             TEXT NOT NULL,
    google_event_id         TEXT NOT NULL,
    recurring_event_id      TEXT,
    title                   TEXT,
    start_time              TEXT,
    end_time                TEXT,
    start_date              TEXT,
    end_date                TEXT,
    original_timezone       TEXT,
    is_all_day              INTEGER NOT NULL DEFAULT 0 CHECK (is_all_day IN (0, 1)),
    status                  TEXT NOT NULL DEFAULT 'confirmed',
    attendees_json          TEXT,
    user_response_status    TEXT,
    filter_passed           INTEGER NOT NULL DEFAULT 0 CHECK (filter_passed IN (0, 1)),
    filter_reason           TEXT,
    html_link               TEXT,
    etag                    TEXT,
    last_synced_at          TEXT,
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL,
    UNIQUE (calendar_id, google_event_id)
);
CREATE INDEX IF NOT EXISTS idx_gce_start ON google_calendar_events(start_time);
CREATE INDEX IF NOT EXISTS idx_gce_start_date ON google_calendar_events(start_date);

-- 앱 설정 (key-value, 값은 문자열/JSON)
CREATE TABLE IF NOT EXISTS app_settings (
    setting_key     TEXT PRIMARY KEY,
    setting_value   TEXT,
    updated_at      TEXT NOT NULL
);
