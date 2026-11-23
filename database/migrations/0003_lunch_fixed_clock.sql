-- 루틴 시작 기준. relative: 출근 시각부터의 경과(분), fixed: 하루 중 고정 시각(0시부터의 분).
-- 점심시간은 출근 시각과 관계없이 11:30(690분)부터 60분으로 고정한다.
ALTER TABLE task_templates ADD COLUMN start_mode TEXT NOT NULL DEFAULT 'relative';

UPDATE task_templates
   SET start_mode = 'fixed',
       relative_start_offset = 690,
       duration_minutes = 60
 WHERE category = 'lunch';
