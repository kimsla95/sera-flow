-- Google Calendar 동기화 보조 컬럼
-- is_owner: 내가 만든(주최한) 일정이거나 내 기본 캘린더의 참석자 없는 일정
-- event_type: default | outOfOffice | focusTime | workingLocation | birthday | fromGmail
ALTER TABLE google_calendar_events ADD COLUMN description TEXT;
ALTER TABLE google_calendar_events ADD COLUMN is_owner INTEGER NOT NULL DEFAULT 0;
ALTER TABLE google_calendar_events ADD COLUMN event_type TEXT;

-- sync_hidden: 동기화 때문에 숨긴 업무. 일정이 다시 유효해지면 복구한다.
-- 사용자가 직접 지운 업무(is_removed=1, sync_hidden=0)는 복구하지 않는다.
ALTER TABLE tasks ADD COLUMN sync_hidden INTEGER NOT NULL DEFAULT 0;
