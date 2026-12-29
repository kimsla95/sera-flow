from app import autostart


def _fake_registry(monkeypatch):
    state = {"value": None, "calls": 0}

    def set_enabled(enabled):
        state["calls"] += 1
        state["value"] = autostart.launch_command() if enabled else None

    monkeypatch.setattr(autostart.sys, "platform", "win32")
    monkeypatch.setattr(autostart, "set_enabled", set_enabled)
    monkeypatch.setattr(autostart, "registered_command", lambda: state["value"])
    monkeypatch.setattr(autostart, "_read_run_value", lambda name: state["value"] if name == autostart.VALUE_NAME else None)
    return state


def test_first_run_turns_on_autostart(db, monkeypatch):
    state = _fake_registry(monkeypatch)
    autostart.apply_default(db)
    assert state["value"] == autostart.launch_command()
    assert db.get_bool("autostart_enabled")
    autostart.apply_default(db)
    assert state["calls"] == 1


def test_user_choice_off_is_kept(db, monkeypatch):
    state = _fake_registry(monkeypatch)
    autostart.apply_default(db)
    state["value"] = None
    db.set_setting("autostart_enabled", False)
    autostart.apply_default(db)
    assert state["value"] is None


def test_moved_program_is_registered_again(db, monkeypatch):
    state = _fake_registry(monkeypatch)
    autostart.apply_default(db)
    state["value"] = '"C:\\old\\pythonw.exe" "C:\\old\\main.py"'
    autostart.apply_default(db)
    assert state["value"] == autostart.launch_command()
