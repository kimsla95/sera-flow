import json
import os
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlencode, urlsplit

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
import requests  # noqa: E402

from app import google_auth as ga  # noqa: E402
from app import google_calendar as gc  # noqa: E402
from app.task_manager import TaskManager  # noqa: E402
from app.timeutil import KST  # noqa: E402

ME = "me@example.com"
TEAM = "team@group.calendar.google.com"
CLIENT = {"installed": {"client_id": "cid", "client_secret": "sec", "auth_uri": "https://evil.test/",
                        "token_uri": "https://evil.test/t"}}


def dt(h, m=0, day=21):
    return datetime(2026, 10, day, h, m, tzinfo=KST)


def ev(eid, h=14, minutes=60, title=None, **kw):
    start = dt(h)
    data = {"id": eid, "summary": title or eid, "status": "confirmed", "organizer": {"email": ME, "self": True},
            "creator": {"email": ME, "self": True}, "start": {"dateTime": start.isoformat(), "timeZone": "Asia/Seoul"},
            "end": {"dateTime": (start + timedelta(minutes=minutes)).isoformat()}}
    data.update(kw)
    return data


def invite(eid, response, h=14, **kw):
    return ev(eid, h, organizer={"email": "boss@example.com"}, creator={"email": "boss@example.com"},
              attendees=[{"email": "boss@example.com", "organizer": True, "responseStatus": "accepted"},
                         {"email": ME, "self": True, "responseStatus": response}], **kw)


def allday(eid, title="워크숍"):
    return ev(eid, title=title, start={"date": "2026-10-21"}, end={"date": "2026-10-22"})


class FakeClient:
    def __init__(self):
        self.cals = [{"id": ME, "name": "내 캘린더", "primary": True}, {"id": TEAM, "name": "팀", "primary": False}]
        self.data = {ME: [], TEAM: []}
        self.error = None

    def calendars(self):
        if self.error:
            raise self.error
        return list(self.cals)

    def events(self, cid, start, end):
        return list(self.data[cid])

    def token(self):
        return {"refresh_token": "r1"}

    def close(self):
        pass


class Clock:
    def __init__(self):
        self.value = dt(9)

    def __call__(self):
        return self.value


@pytest.fixture
def env(db, monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(ga, "CalendarClient", lambda token: client)
    monkeypatch.setattr(ga, "login", lambda config, cancel: {"refresh_token": "r1"})
    clock = Clock()
    manager = TaskManager(db, clock=clock)
    return manager, gc.CalendarSync(manager), client, clock


def do_sync(sync):
    first = not sync.enabled
    result = gc.fetch({}, None if first else sync.selected(), sync.manager.today())
    return sync.apply(result, connected=first)


def gtasks(manager):
    return {t.external_event_id: t for t in manager.tasks() if t.source == "google_calendar"}


def test_events_become_fixed_tasks_and_move_flex(env):
    manager, sync, client, _ = env
    manager.clock_in()
    client.data[ME] = [ev("a", 10, title="기획 회의", description="<b>안건</b><br>A &amp; B"),
                       ev("utc", start={"dateTime": "2026-10-21T06:00:00Z"}, end={"dateTime": "2026-10-21T06:30:00Z"})]
    assert do_sync(sync).added == 2
    tasks = gtasks(manager)
    a = tasks["a"]
    assert (a.start, a.end, a.minutes, a.locked, a.description) == (dt(10), dt(11), 60, True, "안건\nA & B")
    assert tasks["utc"].start == dt(15)
    for t in manager.tasks():
        if t.source == "routine" and t.start and t.category != "lunch":
            assert not (t.start < a.end and a.start < t.end)
    assert manager.status_at(dt(10, 5)).title == "기획 회의"
    assert not do_sync(sync).changed


def test_filters(env, db):
    manager, sync, client, _ = env
    other = ev("other", organizer={"email": TEAM, "self": True}, creator={"email": "x@example.com"},
               attendees=[{"email": TEAM, "self": True, "responseStatus": "accepted"}])
    shared_mine = invite("shared", "accepted", h=15)
    shared_mine["attendees"][1].pop("self")
    client.data[ME] = [ev("own", 9), invite("yes", "accepted", 10), invite("wait", "needsAction", 11),
                       invite("no", "declined", 12), ev("wfh", eventType="workingLocation"),
                       ev("gone", status="cancelled"), ev("zero", minutes=0)]
    client.data[TEAM] = [other, shared_mine, invite("yes", "accepted", 10)]
    do_sync(sync)
    assert set(gtasks(manager)) == {"own", "yes", "wait"}
    sync.set_selected([ME, TEAM])
    do_sync(sync)
    assert set(gtasks(manager)) == {"own", "yes", "wait", "shared"}
    db.set_setting("gcal_only_accepted", True)
    sync.refresh_today()
    assert set(gtasks(manager)) == {"own", "yes", "shared"}
    db.set_setting("gcal_only_accepted", False)
    db.set_setting("gcal_only_my_events", False)
    sync.refresh_today()
    assert set(gtasks(manager)) == {"own", "yes", "wait", "shared", "other"}


def test_shared_calendar_events_without_attendees_and_counts(env, db):
    manager, sync, client, _ = env
    team = dict(organizer={"email": TEAM, "self": True}, creator={"email": "x@example.com"})
    others = [{"email": "x@example.com", "responseStatus": "accepted"}]
    client.data[TEAM] = [
        ev("open", **team), {**allday("open_day"), **team},
        ev("room", 10, attendees=[{"email": "r@resource", "resource": True}], **team),
        ev("theirs", 11, attendees=others, **team), ev("gone", 12, status="cancelled", **team),
        invite("no", "declined", 13),
    ]
    client.data[ME] = [ev("mine")]
    do_sync(sync)
    sync.set_selected([TEAM])
    do_sync(sync)
    assert set(gtasks(manager)) == {"open", "room", "open_day"}
    assert sync.today_counts() == (3, {"내 일정 아님": 1, "참석 거절": 1})
    db.set_setting("gcal_only_accepted", True)
    sync.refresh_today()
    assert set(gtasks(manager)) == {"open", "room", "open_day"}
    db.set_setting("gcal_only_accepted", False)
    db.set_setting("gcal_only_my_events", False)
    sync.refresh_today()
    assert sync.today_counts() == (4, {"참석 거절": 1})


def test_update_cancel_and_user_removal(env):
    manager, sync, client, _ = env
    client.data[ME] = [ev("a"), ev("b", 15), ev("c", 10), ev("d", 16)]
    do_sync(sync)
    t = gtasks(manager)
    manager.update_task(t["a"].id, memo="메모", task_name="바꿈", planned_start=dt(9))
    manager.set_done(t["c"].id, True)
    manager.remove_from_day(t["d"].id)
    client.data[ME] = [ev("a", 13, title="변경"), ev("d", 16)]
    summary = do_sync(sync)
    assert (summary.updated, summary.removed) == (1, 1)
    now = gtasks(manager)
    assert set(now) == {"a", "c"}
    assert (now["a"].name, now["a"].start, now["a"].memo) == ("변경", dt(13), "메모")
    client.data[ME].append(ev("b", 15))
    do_sync(sync)
    assert gtasks(manager)["b"].id == t["b"].id


def test_all_day_placed_in_free_time(env, db):
    manager, sync, client, clock = env
    client.data[ME] = [allday("x"), ev("meet", 10)]
    do_sync(sync)
    day = gtasks(manager)["x"]
    assert day.category == "all_day" and day.minutes == 30 and day.start is None and not day.is_meeting
    manager.clock_in()
    day = gtasks(manager)["x"]
    meet = gtasks(manager)["meet"]
    assert day.start and day.end and day.minutes <= 30 and not day.locked
    assert not (day.start < meet.end and meet.start < day.end)
    for t in manager.tasks():
        if t.source == "routine" and t.start and t.category != "focus":
            assert not (t.start < day.end and day.start < t.end)
    db.set_setting("gcal_show_all_day", False)
    sync.refresh_today()
    assert "x" not in gtasks(manager)


def test_all_day_and_overnight(env, db):
    manager, sync, client, clock = env
    client.data[ME] = [allday("x"), ev("night", 23, 120)]
    do_sync(sync)
    assert gtasks(manager)["night"].end == dt(0, day=22)
    clock.value = dt(0, 10, day=22)
    sync.refresh_today()
    assert "x" not in gtasks(manager)
    assert gtasks(manager)["night"].minutes == 60


def test_disconnect_keeps_done(env, db):
    manager, sync, client, _ = env
    client.data[ME] = [ev("a"), ev("b", 10), allday("x")]
    do_sync(sync)
    manager.set_done(gtasks(manager)["b"].id, True)
    sync.disconnect()
    assert set(gtasks(manager)) == {"b"} and not sync.enabled
    assert db.query_one("SELECT COUNT(*) FROM google_calendar_events")[0] == 0
    do_sync(sync)
    assert set(gtasks(manager)) == {"a", "b", "x"}


def test_auth_store(tmp_path):
    store = ga.AuthStore()
    assert store.client_config() is None
    src = tmp_path / "c.json"
    src.write_text(json.dumps(CLIENT))
    store.import_client(src)
    assert store.client_config()["installed"]["token_uri"] == ga.TOKEN_URI
    for bad in ("nope", "[]", json.dumps({"web": CLIENT["installed"]})):
        with pytest.raises(ga.GoogleCalendarError):
            ga.parse_client_config(bad)
    store.save_token({"refresh_token": "secret-value"})
    assert b"secret-value" not in store.token_path.read_bytes()
    assert store.load_token() == {"refresh_token": "secret-value"}
    store.clear_token()
    assert not store.has_token()


def test_login_loopback(monkeypatch):
    from google_auth_oauthlib.flow import Flow

    got = {}

    def fake_fetch(self, **kw):
        got.update(kw)
        self.oauth2session.token = {"access_token": "acc", "refresh_token": "ref", "expires_at": time.time() + 3600,
                                    "expires_in": 3600, "scope": ga.SCOPES}

    monkeypatch.setattr(Flow, "fetch_token", fake_fetch)

    def browser(url, mode="ok"):
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert q["code_challenge_method"] == "S256" and q["scope"] == ga.SCOPES[0]
        def hit():
            requests.get(q["redirect_uri"] + "favicon.ico", timeout=5)
            requests.get(q["redirect_uri"] + "?" + urlencode({"state": "forged", "code": "bad"}), timeout=5)
            params = {"code": "good"} if mode == "ok" else {"error": "access_denied"}
            requests.get(q["redirect_uri"] + "?" + urlencode({**params, "state": q["state"]}), timeout=5)
        threading.Thread(target=hit, daemon=True).start()
        return True

    config = ga.parse_client_config(json.dumps(CLIENT))
    token = ga.login(config, threading.Event(), open_browser=browser, timeout=10)
    assert got["code"] == "good" and token["refresh_token"] == "ref"
    ga.CalendarClient(token).close()
    with pytest.raises(ga.GoogleCalendarError):
        ga.login(config, threading.Event(), open_browser=lambda u: browser(u, "deny"), timeout=10)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ga.LoginCancelled):
        ga.login(config, cancel, open_browser=lambda u: True)


class Resp:
    def __init__(self, status, body):
        self.status_code, self.body = status, body

    def json(self):
        return self.body


def test_api_client(monkeypatch):
    client = ga.CalendarClient({"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s"})
    calls = []
    replies = [Resp(200, {"items": [{"id": "1"}], "nextPageToken": "p"}), Resp(200, {"items": [{"id": "2"}]}),
               Resp(401, {}), Resp(403, {"error": {"errors": [{"reason": "accessNotConfigured"}]}})]
    monkeypatch.setattr(client._session, "get", lambda url, params, timeout: calls.append((url, dict(params))) or replies.pop(0))
    assert [e["id"] for e in client.events("ko#holiday@x", dt(0), dt(0, day=22))] == ["1", "2"]
    assert "%23holiday%40x" in calls[0][0] and calls[1][1]["pageToken"] == "p"
    with pytest.raises(ga.ReauthRequired):
        client.calendars()
    with pytest.raises(ga.GoogleCalendarError, match="사용 설정"):
        client.calendars()


def wait_idle(service):
    from PySide6.QtTest import QTest
    end = time.time() + 5
    while service.busy and time.time() < end:
        QTest.qWait(10)
    assert not service.busy


def test_ui_flow(env, monkeypatch, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
    from app.controller import AppController
    from app.dialogs import TaskDialog
    from app.main_window import MainWindow
    from app.schedule_popup import SchedulePopup

    app = QApplication.instance() or QApplication([])
    manager, sync, client, clock = env
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warnings.append(a[2])))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    src = tmp_path / "c.json"
    src.write_text(json.dumps(CLIENT))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(src), "")))

    c = AppController(manager.db, manager)
    w = c.main_window = MainWindow(c)
    popup = SchedulePopup(c)
    manager.clock_in()
    client.data[ME] = [invite("m", "needsAction", title="고객 미팅"), allday("x")]
    client.data[TEAM] = [ev("t", 16, title="팀 회의")]

    w.footer_buttons["gcal"].click()
    dlg = c._settings_dialog
    assert dlg.tabs.currentIndex() == dlg.google_tab_index
    dlg.btn_gcal_connect.click()
    wait_idle(c.gcal)
    assert dlg.lbl_gcal_account.text() == ME and dlg.gcal_list.count() == 2
    names = lambda: [w.table.item(r, 3).text() for r in range(w.table.rowCount())]  # noqa: E731
    assert "[회의] 고객 미팅" in names() and "[종일] 워크숍" in names()
    assert "오늘 일정 2건" in w.lbl_gcal.text()
    assert "09:00 동기화됨" in w.lbl_gcal.text()
    popup.refresh()
    assert any("[종일]" in lbl.text() for lbl in popup.body.findChildren(type(popup.title)))

    edit = TaskDialog(None, "edit", gtasks(manager)["m"])
    assert edit.name.isReadOnly() and "planned_start" not in edit.edit_fields()

    dlg.gcal_list.item(1).setCheckState(Qt.CheckState.Checked)
    c.gcal.state_changed.emit()
    dlg.only_accepted.setChecked(True)
    dlg.btn_gcal_sync.click()
    wait_idle(c.gcal)
    assert set(gtasks(manager)) == {"t", "x"}
    assert "오늘 일정 2건 · 필터 제외 1건" in w.lbl_gcal.text()
    assert "수락하지 않은 일정 1건" in dlg.lbl_gcal_status.text()

    c.gcal.auto = True
    client.error = ga.GoogleCalendarError("네트워크 오류")
    c.gcal.poll()
    assert not c.gcal.busy
    clock.value = dt(9, 5)
    c.gcal.poll()
    wait_idle(c.gcal)
    assert "동기화 실패" in w.lbl_gcal.text() and not warnings and "t" in gtasks(manager)
    w.footer_buttons["gcal"].click()
    wait_idle(c.gcal)
    assert warnings == ["네트워크 오류"]

    client.error = ga.ReauthRequired()
    w.footer_buttons["gcal"].click()
    wait_idle(c.gcal)
    assert dlg.btn_gcal_connect.text() == "다시 로그인" and not dlg.btn_gcal_connect.isHidden()
    client.error = None
    dlg.btn_gcal_connect.click()
    wait_idle(c.gcal)
    assert sync.selected() == [ME, TEAM] and not sync.needs_login

    dlg.btn_gcal_disconnect.click()
    assert not gtasks(manager) and not c.gcal.store.has_token()
    assert w.footer_buttons["gcal"].text() == "Google Calendar 연동"
    dlg.reject()
    c.quitting = True
    for x in (popup, w, dlg):
        x.close()
        x.deleteLater()
    app.processEvents()
