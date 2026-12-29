"""설정 창: 일반 / 업무 루틴 / 알림 / Google Calendar / 데이터 및 백업."""
from __future__ import annotations

import logging
import os
from datetime import date, timedelta

from PySide6.QtCore import QDate, QStandardPaths, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.report_exporter import period_for

from app import autostart, paths
from app.styles import WARN
from app.task_manager import TaskManager
from database.db import Database, DatabaseError

log = logging.getLogger(__name__)


def _note(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color:#57606a;")
    return label


class SettingsDialog(QDialog):
    saved = Signal()
    open_routine = Signal()

    def __init__(self, db: Database, manager: TaskManager, parent: QWidget | None = None, controller=None) -> None:
        super().__init__(parent)
        self.db = db
        self.manager = manager
        self.controller = controller
        self.setWindowTitle("설정")
        self.setMinimumSize(600, 480)

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._general_tab(), "일반 설정")
        self.tabs.addTab(self._routine_tab(), "업무 루틴 관리")
        self.tabs.addTab(self._notification_tab(), "알림 설정")
        self.google_tab_index = self.tabs.addTab(self._google_tab(), "Google Calendar 연동")
        self.tabs.addTab(self._data_tab(), "데이터 및 백업")
        layout.addWidget(self.tabs)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("저장")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ------------------------------------------------------------ 탭
    def _general_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.minimize_to_tray = QCheckBox("전체 화면 창을 닫으면 종료하지 않고 위젯/트레이로 숨기기")
        self.minimize_to_tray.setChecked(self.db.get_bool("minimize_to_tray"))
        self.widget_enabled = QCheckBox("프로그램 시작 시 최상단 위젯 표시")
        self.widget_enabled.setChecked(self.db.get_bool("widget_enabled"))
        self.show_main = QCheckBox("프로그램 시작 시 전체 업무 화면도 열기")
        self.show_main.setChecked(self.db.get_bool("show_main_on_start"))
        self.autostart = QCheckBox("Windows 로그인 시 자동 실행")
        self.autostart.setChecked(autostart.is_enabled())
        form.addRow(self.minimize_to_tray)
        form.addRow(self.widget_enabled)
        form.addRow(self.show_main)
        form.addRow(self.autostart)
        form.addRow(_note("자동 실행은 처음 실행할 때 한 번 켜집니다. 여기서 끄면 다시 켜지지 않습니다."))
        return w

    def _routine_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.routine_summary = QLabel()
        self.routine_summary.setWordWrap(True)
        v.addWidget(self.routine_summary)
        btn = QPushButton("업무 루틴 관리 창 열기")
        btn.setObjectName("primary")
        btn.clicked.connect(self.open_routine.emit)
        v.addWidget(btn)
        v.addStretch(1)
        self.refresh_routine_summary()
        return w

    def refresh_routine_summary(self) -> None:
        lines = [f"일정 운영 시간: {self.manager.workday_minutes()}분 (점심 포함)", ""]
        for t in self.manager.templates():
            off = t["relative_start_offset"]
            mode = t["start_mode"] if t["start_mode"] else "relative"
            mark = "" if t["enabled"] else " (사용 안 함)"
            kind = {"daily": "매일", "weekly": "매주", "monthly": "매월"}.get(t["recurrence"] or "daily", "매일")
            if t["recurrence"] == "weekly" and t["weekday"] is not None:
                kind += " " + "월화수목금토일"[int(t["weekday"])]
            if t["recurrence"] == "monthly" and t["month_day"]:
                kind += f" {int(t['month_day'])}일"
            if mode == "fixed":
                when = f"{off // 60:02d}:{off % 60:02d} 고정"
            elif mode == "flex":
                when = "유동"
            else:
                when = f"출근 +{off // 60}:{off % 60:02d}"
            lines.append(f"· [{kind}] {when}  {t['duration_minutes']}분  {t['task_name']}{mark}")
        self.routine_summary.setText("\n".join(lines))

    def _notification_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.notifications = QCheckBox("업무 시작/종료 알림 사용")
        self.notifications.setChecked(self.db.get_bool("notifications_enabled"))
        form.addRow(self.notifications)
        form.addRow(_note("Windows 알림 표시는 4단계에서 구현됩니다. 지금은 설정값만 저장됩니다."))
        return w

    def _google_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.gcal = getattr(self.controller, "gcal", None)
        self._gcal_snapshot = None
        status = QGroupBox("연동 상태")
        sf = QFormLayout(status)
        self.lbl_gcal_account = QLabel("연결되지 않음")
        self.lbl_gcal_status = QLabel("연동 안 됨")
        for label in (self.lbl_gcal_account, self.lbl_gcal_status):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
        sf.addRow("연결 계정", self.lbl_gcal_account)
        sf.addRow("상태", self.lbl_gcal_status)

        self.gcal_help = _note(
            "처음 한 번은 Google Cloud에서 만든 '데스크톱 앱' OAuth 클라이언트 JSON 파일이 필요합니다. "
            '<a href="https://developers.google.com/workspace/calendar/api/quickstart/python">Google 설정 안내</a>'
            " (자세한 순서는 README 참고)"
        )
        self.gcal_help.setOpenExternalLinks(True)
        sf.addRow(self.gcal_help)
        self.gcal_list = QListWidget()
        self.gcal_list.setFixedHeight(96)
        self.gcal_list.setStyleSheet(
            "QListWidget::item { padding:3px; }"
            "QListWidget::indicator { width:13px; height:13px; border:2px solid #8c959f; border-radius:3px; }"
            "QListWidget::indicator:checked { background:#1f6feb; border-color:#1f6feb; }")
        sf.addRow("가져올 캘린더", self.gcal_list)
        self.lbl_gcal_list = sf.labelForField(self.gcal_list)

        row = QHBoxLayout()
        self.btn_gcal_client = QPushButton("OAuth 파일 선택")
        self.btn_gcal_connect = QPushButton("Google 계정 연동")
        self.btn_gcal_connect.setObjectName("primary")
        self.btn_gcal_sync = QPushButton("지금 동기화")
        self.btn_gcal_sync.setObjectName("primary")
        self.btn_gcal_sync.setToolTip("현재 옵션을 저장하고 바로 동기화합니다.")
        self.btn_gcal_disconnect = QPushButton("연동 해제")
        self.btn_gcal_client.clicked.connect(self._gcal_pick_client)
        self.btn_gcal_connect.clicked.connect(self._gcal_connect)
        self.btn_gcal_sync.clicked.connect(lambda: self._save_google(then_sync=True))
        self.btn_gcal_disconnect.clicked.connect(self._gcal_disconnect)
        for btn in (self.btn_gcal_client, self.btn_gcal_connect, self.btn_gcal_sync, self.btn_gcal_disconnect):
            btn.setAutoDefault(False)
            btn.setEnabled(self.gcal is not None)
            row.addWidget(btn)
        row.addStretch(1)
        sf.addRow(row)
        v.addWidget(status)

        opts = QGroupBox("가져오기 옵션")
        of = QFormLayout(opts)
        self.only_mine = QCheckBox("내가 참석자로 포함된 일정만 가져오기")
        self.only_mine.setChecked(self.db.get_bool("gcal_only_my_events"))
        self.only_accepted = QCheckBox("참석 수락한 일정만 가져오기")
        self.only_accepted.setChecked(self.db.get_bool("gcal_only_accepted"))
        self.show_all_day = QCheckBox("종일 일정을 여유 시간에 배치")
        self.show_all_day.setChecked(self.db.get_bool("gcal_show_all_day"))
        self.auto_sync = QCheckBox("자동 동기화 주기")
        self.auto_sync.setChecked(self.db.get_bool("gcal_auto_sync"))
        self.interval = QSpinBox()
        self.interval.setRange(1, 120)
        self.interval.setSuffix(" 분")
        self.interval.setValue(self.db.get_int("gcal_sync_interval_minutes", 5))
        self.only_mine.setToolTip("참석자가 지정된 일정 중 내가 빠진 일정을 제외합니다.\n"
                                  "참석자가 없는 일정은 선택한 캘린더에서 모두 가져옵니다.")
        self.show_all_day.setToolTip("종일 일정은 30분 업무로 만들어, 회의와 고정 업무를 배치한 뒤 남는 시간에 넣습니다.")
        of.addRow(self.only_mine)
        of.addRow(self.only_accepted)
        of.addRow(self.show_all_day)
        auto_row = QHBoxLayout()
        auto_row.addWidget(self.auto_sync)
        auto_row.addWidget(self.interval)
        auto_row.addStretch(1)
        self.auto_sync.toggled.connect(self.interval.setEnabled)
        self.interval.setEnabled(self.auto_sync.isChecked())
        of.addRow(auto_row)
        of.addRow(_note("참석자 필터는 참석자가 지정된 일정에만 적용됩니다. 일정은 읽기만 하며 원본은 바꾸지 않습니다."))
        v.addWidget(opts)
        v.addStretch(1)
        if self.gcal is not None:
            self.gcal.state_changed.connect(self._refresh_google)
            self._refresh_google()
        return w

    def _checked_calendars(self) -> list[str]:
        items = (self.gcal_list.item(i) for i in range(self.gcal_list.count()))
        return [it.data(Qt.ItemDataRole.UserRole) for it in items if it.checkState() == Qt.CheckState.Checked]

    def _refresh_google(self) -> None:
        g = self.gcal
        sync = g.sync
        connected, relogin, busy = g.connected(), sync.needs_login, g.busy
        has_client = g.store.client_config() is not None
        self.lbl_gcal_account.setText((sync.account() or "연결됨") if connected else "연결되지 않음")
        self.lbl_gcal_status.setText(g.status_line(detail=True))
        self.lbl_gcal_status.setStyleSheet(f"color:{WARN};" if g.has_error() else "")
        self.gcal_help.setVisible(not connected and not has_client)
        self.gcal_list.setVisible(connected)
        self.lbl_gcal_list.setVisible(connected)
        self.gcal_list.setEnabled(busy != "connect")

        self.btn_gcal_client.setText("OAuth 파일 변경" if has_client else "OAuth 파일 선택")
        self.btn_gcal_client.setVisible(not connected)
        self.btn_gcal_client.setEnabled(not busy)
        self.btn_gcal_connect.setVisible(not connected or relogin or busy == "connect")
        self.btn_gcal_connect.setText(
            "로그인 취소" if busy == "connect" else "다시 로그인" if connected else "Google 계정 연동")
        self.btn_gcal_connect.setEnabled(busy in (None, "connect"))
        self.btn_gcal_sync.setVisible(connected and not relogin)
        self.btn_gcal_sync.setEnabled(not busy)
        self.btn_gcal_disconnect.setVisible(connected)
        self.btn_gcal_disconnect.setEnabled(not busy)

        # 저장 전에 바꾼 체크가 자동 동기화 때 풀리지 않도록, 데이터가 달라졌을 때만 다시 채운다.
        snapshot = (sync.calendars(), sync.selected())
        if snapshot != self._gcal_snapshot:
            self._gcal_snapshot = snapshot
            self.gcal_list.clear()
            calendars, selected = snapshot
            for cal in calendars:
                item = QListWidgetItem(cal["name"] + (" (기본)" if cal.get("primary") else ""))
                item.setData(Qt.ItemDataRole.UserRole, cal["id"])
                item.setToolTip(cal["id"])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if cal["id"] in selected else Qt.CheckState.Unchecked)
                self.gcal_list.addItem(item)

    def _gcal_pick_client(self) -> bool:
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        path, _ = QFileDialog.getOpenFileName(self, "OAuth 클라이언트 JSON 선택", folder, "JSON 파일 (*.json)")
        if not path:
            return False
        ok = self.controller.run(self, lambda: self.gcal.store.import_client(path) or True)
        self._refresh_google()
        return bool(ok)

    def _gcal_connect(self) -> None:
        if self.gcal.busy == "connect":
            self.gcal.cancel_login()
            return
        if self.gcal.store.client_config() is None and not self._gcal_pick_client():
            return
        if self._save_google():
            self.gcal.connect_account()

    def _gcal_disconnect(self) -> None:
        if QMessageBox.question(
            self, "Google Calendar",
            "Google 계정 연동을 해제할까요?\n\n이 PC의 로그인 정보를 지우고, 오늘 가져온 미완료 일정을 시간표에서 뺍니다.\n"
            "완료·진행 중으로 기록한 일정은 남고, Google Calendar 원본은 바뀌지 않습니다.",
        ) == QMessageBox.StandardButton.Yes:
            self.controller.run(self, self.gcal.disconnect_account)

    def _save_google(self, then_sync: bool = False) -> bool:
        try:
            self.db.set_setting("gcal_only_my_events", self.only_mine.isChecked())
            self.db.set_setting("gcal_only_accepted", self.only_accepted.isChecked())
            self.db.set_setting("gcal_show_all_day", self.show_all_day.isChecked())
            self.db.set_setting("gcal_auto_sync", self.auto_sync.isChecked())
            self.db.set_setting("gcal_sync_interval_minutes", self.interval.value())
            if self.gcal is None:
                return True
            changed = False
            if self.gcal.connected() and self.gcal_list.count():
                chosen = self._checked_calendars()
                changed = set(chosen) != set(self.gcal.sync.selected())
                if changed:
                    self.gcal.sync.set_selected(chosen)
        except DatabaseError as exc:
            QMessageBox.warning(self, "설정", str(exc))
            return False
        self.gcal.settings_applied(changed, then_sync=then_sync)
        return True

    def _data_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        form = QFormLayout()
        path_label = QLabel(str(self.db.path))
        path_label.setWordWrap(True)
        form.addRow("데이터베이스", path_label)
        form.addRow("스키마 버전", QLabel(f"v{self.db.schema_version}"))
        v.addLayout(form)
        row = QHBoxLayout()
        b1 = QPushButton("데이터 폴더 열기")
        b1.clicked.connect(lambda: self._open(self.db.path.parent))
        b2 = QPushButton("지금 백업")
        b2.clicked.connect(self._backup)
        b3 = QPushButton("로그 폴더 열기")
        b3.clicked.connect(lambda: self._open(paths.logs_dir()))
        for b in (b1, b2, b3):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        v.addWidget(_note("백업 파일은 데이터 폴더의 backups 폴더에 저장됩니다. 복구 방법은 README를 참고하세요."))
        v.addWidget(self._export_box())
        v.addStretch(1)
        return w

    def _export_box(self) -> QGroupBox:
        box = QGroupBox("업무 기록 내보내기")
        form = QFormLayout(box)
        self.export_kind = QComboBox()
        self.export_kind.addItem("일일 업무", "daily")
        self.export_kind.addItem("주간 업무", "weekly")
        self.export_kind.addItem("월간 업무", "monthly")
        today = self.manager.today()
        self.export_date = QDateEdit(QDate(today.year, today.month, today.day))
        self.export_date.setCalendarPopup(True)
        self.export_date.setDisplayFormat("yyyy-MM-dd")
        date_row = QHBoxLayout()
        prev_btn = QPushButton("이전")
        next_btn = QPushButton("다음")
        prev_btn.clicked.connect(lambda: self._shift_export(-1))
        next_btn.clicked.connect(lambda: self._shift_export(1))
        date_row.addWidget(self.export_date, 1)
        date_row.addWidget(prev_btn)
        date_row.addWidget(next_btn)
        self.export_period = QLabel()
        self.export_period.setWordWrap(True)
        export_btn = QPushButton("TXT로 내보내기")
        export_btn.clicked.connect(self._export_report)
        form.addRow("종류", self.export_kind)
        form.addRow("기준 날짜", date_row)
        form.addRow("기간", self.export_period)
        form.addRow("", export_btn)
        self.export_kind.currentIndexChanged.connect(self._refresh_export_period)
        self.export_date.dateChanged.connect(self._refresh_export_period)
        self._refresh_export_period()
        return box

    def _export_ref(self) -> date:
        picked = self.export_date.date()
        return date(picked.year(), picked.month(), picked.day())

    def _shift_export(self, direction: int) -> None:
        kind = self.export_kind.currentData()
        current = self._export_ref()
        if kind == "weekly":
            current += timedelta(days=7 * direction)
        elif kind == "monthly":
            month_index = current.month - 1 + direction
            year = current.year + month_index // 12
            month = month_index % 12 + 1
            current = current.replace(year=year, month=month, day=1)
        else:
            current += timedelta(days=direction)
        self.export_date.setDate(QDate(current.year, current.month, current.day))

    def _refresh_export_period(self) -> None:
        kind = self.export_kind.currentData()
        start, end = period_for(kind, self._export_ref())
        if start == end:
            text = f"{start.isoformat()} ({'월화수목금토일'[start.weekday()]})"
        else:
            text = f"{start.isoformat()} ~ {end.isoformat()}"
        self.export_period.setText(text)

    def _export_report(self) -> None:
        if self.controller is None:
            return
        kind = self.export_kind.currentData()
        self.controller.export_report(kind, self, self._export_ref())

    # ------------------------------------------------------------ 동작
    def _open(self, folder) -> None:
        try:
            os.startfile(str(folder))  # type: ignore[attr-defined]
        except OSError:
            log.exception("폴더 열기 실패")
            QMessageBox.warning(self, "설정", f"폴더를 열 수 없습니다.\n{folder}")

    def _backup(self) -> None:
        try:
            target = self.db.backup("manual")
        except Exception:
            log.exception("수동 백업 실패")
            QMessageBox.warning(self, "설정", "백업에 실패했습니다. 로그를 확인하세요.")
            return
        QMessageBox.information(self, "설정", f"백업을 만들었습니다.\n{target}")

    def _save(self) -> None:
        try:
            self.db.set_setting("minimize_to_tray", self.minimize_to_tray.isChecked())
            self.db.set_setting("widget_enabled", self.widget_enabled.isChecked())
            self.db.set_setting("show_main_on_start", self.show_main.isChecked())
            self.db.set_setting("notifications_enabled", self.notifications.isChecked())
        except DatabaseError as exc:
            QMessageBox.warning(self, "설정", str(exc))
            return
        if not self._save_google():
            return
        want = self.autostart.isChecked()
        if want != autostart.is_enabled():
            try:
                autostart.set_enabled(want)
                self.db.set_setting("autostart_enabled", want)
            except OSError:
                log.exception("자동 실행 설정 실패")
                QMessageBox.warning(self, "설정", "자동 실행 설정을 변경하지 못했습니다. 로그를 확인하세요.")
        self.saved.emit()
        self.accept()
