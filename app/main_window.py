"""전체 업무 관리 화면.

버튼 활성화 규칙
- 출근: 오늘 출근 기록이 없거나 이미 퇴근한 경우 활성(퇴근 후 누르면 수정/재시작 선택).
- 퇴근: 출근했고 아직 퇴근하지 않은 경우에만 활성.
- 출근 시각 수정: 출근 기록이 있을 때 활성.
- 선택 업무 수정: 오늘의 시간표에서 업무를 선택했을 때 활성.
- 업무 삭제: 오늘의 시간표, 이번 주, 이번 달 목록 중 마지막으로 고른 업무가 있을 때 활성.
- 나머지(긴급 업무/업무 추가, 미배정 업무, 루틴 설정, 설정): 항상 활성.
"""
from __future__ import annotations

import ctypes
import logging
import sys
from datetime import date

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import APP_NAME, APP_VERSION
from app.icons import app_icon
from app.styles import CURRENT_BG, DONE_FG, MEETING, WARN
from app.task_manager import PRIORITY_LABELS, SOURCE_LABELS, STATUS_LABELS
from app.timeutil import fmt_hm

log = logging.getLogger(__name__)

WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]
TABLE_HEADERS = ["완료", "시작", "종료", "업무명", "상태", "우선순위", "출처", "비고"]
C_DONE, C_START, C_END, C_NAME, C_STATUS, C_PRIORITY, C_SOURCE, C_NOTE = range(8)
DEFAULT_SIZE = (1040, 820)


class MainWindow(QMainWindow):
    def __init__(self, controller) -> None:
        super().__init__()
        self.controller = controller
        self.db = controller.db
        self.manager = controller.manager
        self._loading = False
        self._tray_hint_shown = False
        self.setWindowTitle(f"{APP_NAME} - 업무 시간관리")
        self.setWindowIcon(app_icon())
        self.resize(*DEFAULT_SIZE)
        self.setMinimumSize(640, 480)

        central = QWidget()
        central.setObjectName("central")
        root = QVBoxLayout(central)
        root.addWidget(self._build_header())
        root.addWidget(self._build_schedule(), stretch=3)
        root.addLayout(self._build_checklists(), stretch=2)
        root.addLayout(self._build_footer())
        # 화면이 작으면 내용이 잘리지 않고 스크롤된다.
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidget(central)
        self.setCentralWidget(self.scroll)

        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tick)
        self._clock.start(1000)

        controller.changed.connect(self.refresh)
        controller.tick.connect(self.refresh)
        controller.tick.connect(self.check_scale)
        controller.settings_changed.connect(self.refresh)
        controller.gcal.state_changed.connect(self._refresh_gcal)
        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.connect(lambda *_: QTimer.singleShot(1000, self.check_scale))
            app.screenRemoved.connect(lambda *_: QTimer.singleShot(1000, self.check_scale))
        self._tick()
        self.refresh()

    # ---------------------------------------------------------------- 상단
    def _build_header(self) -> QWidget:
        box = QGroupBox("오늘")
        grid = QGridLayout(box)

        self.lbl_date = QLabel()
        self.lbl_date.setStyleSheet("font-size: 16pt; font-weight: bold;")
        self.lbl_clock = QLabel()
        self.lbl_clock.setStyleSheet("font-size: 16pt;")
        self.lbl_clock_in = QLabel()
        self.lbl_end = QLabel()
        self.lbl_progress = QLabel()
        self.lbl_progress.setWordWrap(True)
        self.lbl_now_task = QLabel()
        self.lbl_now_task.setStyleSheet("font-size: 11pt; font-weight: bold; color:#1f6feb;")
        self.lbl_now_task.setWordWrap(True)
        self.lbl_gcal = QLabel()
        self.lbl_gcal.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_gcal.setMaximumWidth(320)
        self.lbl_gcal.setWordWrap(True)

        self.btn_clock_in = QPushButton("출근")
        self.btn_clock_in.setObjectName("primary")
        self.btn_clock_out = QPushButton("퇴근")
        self.btn_edit_in = QPushButton("출근 시각 수정")
        for btn in (self.btn_clock_in, self.btn_clock_out):
            btn.setMinimumSize(120, 46)
            btn.setStyleSheet("font-size: 12pt;")
        self.btn_clock_in.clicked.connect(lambda: self.controller.clock_in(self))
        self.btn_clock_out.clicked.connect(lambda: self.controller.clock_out(self))
        self.btn_edit_in.clicked.connect(lambda: self.controller.edit_clock_in(self))

        grid.addWidget(self.lbl_date, 0, 0)
        grid.addWidget(self.lbl_clock, 0, 1)
        grid.addWidget(self.btn_clock_in, 0, 2, 2, 1)
        grid.addWidget(self.btn_clock_out, 0, 3, 2, 1)
        grid.addWidget(self.lbl_clock_in, 1, 0)
        grid.addWidget(self.lbl_end, 1, 1)
        grid.addWidget(self.lbl_now_task, 2, 0, 1, 2)
        grid.addWidget(self.btn_edit_in, 2, 2, 1, 2)
        grid.addWidget(self.lbl_progress, 3, 0, 1, 2)
        grid.addWidget(self.lbl_gcal, 3, 2, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        return box

    # ---------------------------------------------------------------- 중앙
    def _build_schedule(self) -> QWidget:
        box = QGroupBox("오늘의 시간표")
        layout = QVBoxLayout(box)
        self.table = QTableWidget(0, len(TABLE_HEADERS))
        self.table.setHorizontalHeaderLabels(TABLE_HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        header = self.table.horizontalHeader()
        for col in range(len(TABLE_HEADERS)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(C_NAME, QHeaderView.ResizeMode.Stretch)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemDoubleClicked.connect(lambda item: self._edit_row(item.row()))
        self.table.itemSelectionChanged.connect(lambda: self._on_list_selected(self.table))
        self._active_list = self.table
        self.lbl_all_day = QLabel()
        self.lbl_all_day.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_all_day.setWordWrap(True)
        self.lbl_all_day.setStyleSheet(f"color:{MEETING}; font-weight:bold;")
        self.lbl_all_day.hide()
        layout.addWidget(self.lbl_all_day)
        layout.addWidget(self.table)

        self.lbl_empty = QLabel()
        self.lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty.setStyleSheet("color:#57606a;")
        layout.addWidget(self.lbl_empty)
        hint = QLabel("완료 칸을 체크하면 완료 시각이 기록됩니다. 업무를 더블클릭하면 상세 내용(실제 수행 내용, 지연 사유 등)을 수정할 수 있습니다.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#57606a; font-size:9pt;")
        layout.addWidget(hint)
        return box

    def _build_checklists(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.week_box = QGroupBox("이번 주 해야 할 일")
        self.month_box = QGroupBox("이번 달 해야 할 일")
        self.week_table = self._check_table()
        self.month_table = self._check_table()
        self.week_empty = self._check_empty("이번 주 반복 업무가 없습니다.")
        self.month_empty = self._check_empty("이번 달 반복 업무가 없습니다.")
        for box, table, empty in (
            (self.week_box, self.week_table, self.week_empty),
            (self.month_box, self.month_table, self.month_empty),
        ):
            layout = QVBoxLayout(box)
            layout.addWidget(table)
            layout.addWidget(empty)
            row.addWidget(box)
        return row

    def _check_table(self) -> QTableWidget:
        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(["완료", "날짜", "업무명"])
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        table.setMinimumHeight(120)
        table.itemChanged.connect(self._on_item_changed)
        table.itemDoubleClicked.connect(lambda item, t=table: self._edit_check_row(t, item.row()))
        table.itemSelectionChanged.connect(lambda t=table: self._on_list_selected(t))
        return table

    @staticmethod
    def _check_empty(text: str) -> QLabel:
        label = QLabel(text)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet("color:#57606a;")
        return label

    # ---------------------------------------------------------------- 하단
    def _build_footer(self) -> QVBoxLayout:
        rows = QVBoxLayout()
        row1 = QHBoxLayout()
        row2 = QHBoxLayout()
        c = self.controller
        spec = [
            (row1, "urgent", "긴급 업무 추가", lambda: c.add_task(self, urgent=True)),
            (row1, "add", "업무 추가", lambda: c.add_task(self)),
            (row1, "edit", "선택 업무 수정", lambda: self._edit_row(self.table.currentRow())),
            (row1, "delete", "업무 삭제", self._delete_selected),
            (row1, "unassigned", "미배정 업무", lambda: c.show_unassigned(self)),
            (row2, "routine", "업무 루틴 관리", lambda: c.open_routine_settings(self)),
            (row2, "meeting", "회의 중 숨기기", c.toggle_meeting_hidden),
            (row2, "gcal", "Google Calendar 연동", lambda: c.gcal_action(self)),
            (row2, "settings", "설정", lambda: c.open_settings(self)),
        ]
        self.footer_buttons: dict[str, QPushButton] = {}
        for row, key, text, slot in spec:
            btn = QPushButton(text)
            btn.setMinimumHeight(36)
            btn.clicked.connect(slot)
            row.addWidget(btn)
            self.footer_buttons[key] = btn
        self.btn_widget = QPushButton("위젯으로 돌아가기")
        self.btn_widget.setMinimumHeight(36)
        self.btn_widget.clicked.connect(self._back_to_widget)
        row1.addWidget(self.btn_widget)
        rows.addLayout(row1)
        rows.addLayout(row2)
        return rows

    # ---------------------------------------------------------------- 갱신
    def _tick(self) -> None:
        now = self.manager.now()
        self.lbl_date.setText(f"{now:%Y-%m-%d} ({WEEKDAYS[now.weekday()]})")
        self.lbl_clock.setText(f"현재 시각 {now:%H:%M:%S}")

    def _update_buttons(self) -> None:
        s = self.manager.session()
        clocked_in = bool(s and s.clock_in)
        working = clocked_in and not s.clock_out  # type: ignore[union-attr]
        self.btn_clock_in.setEnabled(not working)
        self.btn_clock_in.setToolTip("" if not working else "이미 출근했습니다. 수정은 '출근 시각 수정'을 사용하세요.")
        self.btn_clock_out.setEnabled(working)
        self.btn_clock_out.setToolTip("" if working else "출근 중일 때만 퇴근을 기록할 수 있습니다.")
        self.btn_edit_in.setEnabled(clocked_in)
        self.footer_buttons["edit"].setEnabled(self.table.currentRow() >= 0 and self.table.rowCount() > 0)
        self.footer_buttons["delete"].setEnabled(self._selected_task_id() is not None)

    def _refresh_gcal(self) -> None:
        g = self.controller.gcal
        ready = g.connected() and not g.sync.needs_login
        self.lbl_gcal.setText(f"Google Calendar: {g.status_line()}")
        self.lbl_gcal.setToolTip(g.counts_text(detail=True))
        self.lbl_gcal.setStyleSheet(f"color:{WARN if g.has_error() else '#57606a'};")
        btn = self.footer_buttons["gcal"]
        btn.setText("캘린더 동기화" if ready else "Google Calendar 연동")
        btn.setEnabled(not (ready and g.busy))

    def refresh(self) -> None:
        try:
            self._refresh()
        except Exception:
            log.exception("메인 화면 갱신 실패")
            self.statusBar().showMessage("화면을 갱신하지 못했습니다. 로그를 확인하세요.")

    def _refresh(self) -> None:
        m = self.manager
        now = m.now()
        m.ensure_checklists(now.date())
        s = m.session()
        bounds = m.day_bounds(s) if s else None
        if s and s.clock_in:
            out = f" / 퇴근 {fmt_hm(s.clock_out)}" if s.clock_out else ""
            self.lbl_clock_in.setText(f"출근 시각: {fmt_hm(s.clock_in)}{out}")
            self.lbl_end.setText(f"예상 일정 종료: {fmt_hm(bounds[1])}" if bounds else "")
        else:
            self.lbl_clock_in.setText("출근 시각: 출근 전")
            self.lbl_end.setText("예상 일정 종료: --:--")

        status = m.status_at(now)
        if status.state == "working":
            self.lbl_now_task.setText(f"지금 해야 하는 일: {status.title}  ({status.detail})")
        else:
            self.lbl_now_task.setText(f"{status.title}" + (f"  ·  {status.detail}" if status.detail else ""))

        week_start, week_end = m.week_bounds(now.date())
        month_start, month_end = m.month_bounds(now.date())
        week_tasks = m.period_tasks(week_start, week_end, "weekly")
        month_tasks = m.period_tasks(month_start, month_end, "monthly")
        self.week_box.setTitle(self._period_title("이번 주 해야 할 일", week_start, week_end, week_tasks))
        self.month_box.setTitle(self._period_title("이번 달 해야 할 일", month_start, month_end, month_tasks))

        self._refresh_gcal()
        all_day = m.all_day_events(now.date())
        self.lbl_all_day.setText("종일 일정: " + " · ".join(all_day) if all_day else "")
        self.lbl_all_day.setVisible(bool(all_day))

        tasks = m.tasks()
        conflict_ids = m.conflict_ids()
        done_n = sum(1 for t in tasks if t.done)
        unassigned_n = sum(1 for t in tasks if t.status == "unassigned")
        parts = [f"진행 상태: 완료 {done_n} / 전체 {len(tasks)}"]
        if status.delayed:
            parts.append(f"지연 {status.delayed}건")
        if unassigned_n:
            parts.append(f"미배정 {unassigned_n}건")
        if conflict_ids:
            parts.append(f"일정 충돌 {len(m.conflicts())}건")
        self.lbl_progress.setText(" · ".join(parts))
        self.lbl_progress.setStyleSheet(f"color:{WARN};" if (unassigned_n or conflict_ids or status.delayed) else "")
        self.footer_buttons["unassigned"].setText(f"미배정 업무 ({unassigned_n})" if unassigned_n else "미배정 업무")

        selected_id = None
        row = self.table.currentRow()
        if 0 <= row < self.table.rowCount():
            item = self.table.item(row, C_NAME)
            selected_id = item.data(Qt.ItemDataRole.UserRole) if item else None

        self._loading = True
        try:
            self._fill_checklist(self.week_table, self.week_empty, week_tasks)
            self._fill_checklist(self.month_table, self.month_empty, month_tasks)
            self.table.setRowCount(len(tasks))
            current = set(status.current_ids)
            bold = QFont()
            bold.setBold(True)
            for r, t in enumerate(tasks):
                done_item = QTableWidgetItem("✔ 완료" if t.done else "")
                done_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                done_item.setCheckState(Qt.CheckState.Checked if t.done else Qt.CheckState.Unchecked)
                done_item.setData(Qt.ItemDataRole.UserRole, t.id)
                notes = []
                if t.id in current:
                    notes.append("▶ 지금")
                if t.id in conflict_ids:
                    notes.append("⚠ 시간 충돌")
                if not t.done and t.end and t.end <= now and t.status in ("planned", "in_progress"):
                    notes.append("지연")
                if t.status == "unassigned":
                    notes.append(t.unassigned_reason or "미배정")
                elif not t.start:
                    notes.append("출근 후 배정")
                if t.locked:
                    notes.append("시간 고정")
                if t.is_meeting:
                    notes.append("회의")
                values = [
                    done_item,
                    QTableWidgetItem(fmt_hm(t.start) if t.start else "-"),
                    QTableWidgetItem(fmt_hm(t.end) if t.end else "-"),
                    QTableWidgetItem(
                        ("[회의] " if t.is_meeting else "")
                        + ("[긴급] " if t.source == "urgent" else "")
                        + (f"[{t.routine_label}] " if t.routine_label else "")
                        + t.name
                    ),
                    QTableWidgetItem(STATUS_LABELS.get(t.status, t.status)),
                    QTableWidgetItem(PRIORITY_LABELS.get(t.priority, str(t.priority))),
                    QTableWidgetItem(SOURCE_LABELS.get(t.source, t.source)),
                    QTableWidgetItem(" · ".join(notes)),
                ]
                values[C_NAME].setData(Qt.ItemDataRole.UserRole, t.id)
                values[C_NAME].setToolTip(t.description or t.name)
                for c, item in enumerate(values):
                    if c != C_DONE:
                        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                    if t.id in current:
                        item.setBackground(QBrush(QColor(CURRENT_BG)))
                        item.setFont(bold)
                    if t.done:
                        item.setForeground(QBrush(QColor(DONE_FG)))
                    elif t.status == "unassigned" or t.id in conflict_ids:
                        item.setForeground(QBrush(QColor(WARN)))
                    elif t.is_meeting and c == C_NAME:
                        item.setForeground(QBrush(QColor(MEETING)))
                    self.table.setItem(r, c, item)
                if t.id == selected_id:
                    self.table.selectRow(r)
        finally:
            self._loading = False

        if tasks:
            self.lbl_empty.setText("")
            self.lbl_empty.hide()
        else:
            self.lbl_empty.setText(
                "출근 버튼을 누르면 오늘의 시간표가 생성됩니다." if not (s and s.clock_in) else "오늘 등록된 업무가 없습니다."
            )
            self.lbl_empty.show()
        self.statusBar().showMessage(
            f"v{APP_VERSION} · DB 스키마 v{self.db.schema_version} · 데이터 위치: {self.db.path.parent}"
        )
        self._update_buttons()

    # ---------------------------------------------------------------- 동작
    @staticmethod
    def _period_title(title: str, start, end, tasks) -> str:
        done = sum(1 for t in tasks if t.done)
        return f"{title}  ·  {start:%m/%d}–{end:%m/%d}  ·  완료 {done}/{len(tasks)}"

    def _fill_checklist(self, table: QTableWidget, empty: QLabel, tasks) -> None:
        table.setRowCount(len(tasks))
        for r, t in enumerate(tasks):
            done_item = QTableWidgetItem("✔ 완료" if t.done else "")
            done_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            done_item.setCheckState(Qt.CheckState.Checked if t.done else Qt.CheckState.Unchecked)
            done_item.setData(Qt.ItemDataRole.UserRole, t.id)
            when = date.fromisoformat(t.work_date)
            values = [
                done_item,
                QTableWidgetItem(f"{when:%m/%d} ({WEEKDAYS[when.weekday()]})"),
                QTableWidgetItem(t.name),
            ]
            values[2].setToolTip(t.description or t.name)
            for c, item in enumerate(values):
                if c != 0:
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                if t.done:
                    item.setForeground(QBrush(QColor(DONE_FG)))
                table.setItem(r, c, item)
        empty.setVisible(not tasks)

    def _on_list_selected(self, table: QTableWidget) -> None:
        self._active_list = table
        if hasattr(self, "footer_buttons"):
            self._update_buttons()

    def _selected_task_id(self) -> int | None:
        table = getattr(self, "_active_list", None)
        if table is None:
            return None
        row = table.currentRow()
        if row < 0:
            return None
        item = table.item(row, C_NAME if table is self.table else 0)
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _delete_selected(self) -> None:
        task_id = self._selected_task_id()
        if task_id is not None:
            self.controller.delete_task(task_id, self)

    def _edit_check_row(self, table: QTableWidget, row: int) -> None:
        if row < 0 or row >= table.rowCount():
            return
        item = table.item(row, 0)
        if item is not None:
            self.controller.edit_task(item.data(Qt.ItemDataRole.UserRole), self)

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading or item.column() != C_DONE:
            return
        task_id = item.data(Qt.ItemDataRole.UserRole)
        if task_id is None:
            return
        done = item.checkState() == Qt.CheckState.Checked
        QTimer.singleShot(0, lambda: self.controller.set_done(task_id, done, self))

    def _edit_row(self, row: int) -> None:
        if row < 0 or row >= self.table.rowCount():
            return
        item = self.table.item(row, C_NAME)
        if item is not None:
            self.controller.edit_task(item.data(Qt.ItemDataRole.UserRole), self)

    # ---------------------------------------------------------------- 표시
    def show_fitted(self) -> None:
        """현재 화면 배율에 맞춰 창을 띄운다.

        노트북(125%)과 모니터(100%)를 오가는 동안 윈도우가 창을 옮기면 Qt가 배율 변경을 놓쳐
        내용이 큰 배율로 그려지고 오른쪽과 아래가 잘린다. 이때는 창을 새로 만든다.
        """
        if self.isMinimized():
            self.showNormal()
        if self.windowHandle() is None:
            self._place_first()
        elif not self.isVisible() or self.scale_mismatch():
            if self.isVisible():
                log.info("전체 화면 배율이 맞지 않아 창을 다시 만듭니다")
            self.hide()
            self.destroy()
            self.fit_to_screen()
        self.show()
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(0, self.fit_to_screen)

    def _place_first(self) -> None:
        widget = self.controller.widget
        screen = None
        if widget is not None and widget.isVisible():
            screen = widget.screen()
        screen = screen or QGuiApplication.primaryScreen()
        if screen is None:
            return
        self.setScreen(screen)
        avail = screen.availableGeometry()
        width = min(DEFAULT_SIZE[0], avail.width() - 16)
        height = min(DEFAULT_SIZE[1], avail.height() - 40)
        self.resize(max(width, self.minimumWidth()), max(height, self.minimumHeight()))
        self.move(avail.left() + (avail.width() - self.width()) // 2, avail.top() + max(0, (avail.height() - self.height()) // 2 - 16))

    def scale_mismatch(self) -> bool:
        if sys.platform != "win32" or self.windowHandle() is None:
            return False
        try:
            hwnd = ctypes.c_void_p(int(self.winId()))
            user32 = ctypes.windll.user32
            dpr = self.devicePixelRatioF()
            dpi = user32.GetDpiForWindow(hwnd)
            if dpi and abs(dpi / 96 - dpr) > 0.01:
                return True
            rect = (ctypes.c_long * 4)()
            if self.isVisible() and user32.GetClientRect(hwnd, ctypes.byref(rect)):
                native_w, native_h = rect[2], rect[3]
                return abs(native_w - round(self.width() * dpr)) > 4 or abs(native_h - round(self.height() * dpr)) > 4
        except Exception:
            log.exception("전체 화면 배율 확인 실패")
        return False

    def fit_to_screen(self) -> None:
        frame = self.frameGeometry()
        screen = QGuiApplication.screenAt(frame.center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        extra_w = max(0, frame.width() - self.width())
        extra_h = max(0, frame.height() - self.height())
        width = min(self.width(), avail.width() - extra_w)
        height = min(self.height(), avail.height() - extra_h)
        if (width, height) != (self.width(), self.height()):
            self.resize(max(width, self.minimumWidth()), max(height, self.minimumHeight()))
        frame = self.frameGeometry()
        x = max(avail.left(), min(frame.left(), avail.right() - frame.width() + 1))
        y = max(avail.top(), min(frame.top(), avail.bottom() - frame.height() + 1))
        if (x, y) != (frame.left(), frame.top()):
            self.move(x, y)

    def check_scale(self) -> None:
        if self.isVisible() and self.scale_mismatch():
            self.show_fitted()

    def _back_to_widget(self) -> None:
        self.hide()
        self.controller.on_main_closed()
        if self.controller.widget is not None:
            self.controller.widget.show()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.controller.quitting:
            event.accept()
            return
        if self.db.get_bool("minimize_to_tray"):
            event.ignore()
            self.hide()
            self.controller.on_main_closed()
            if self.controller.tray is not None and not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.controller.tray.show_message(
                    APP_NAME, "전체 화면을 숨겼습니다. 위젯을 오른쪽 클릭하거나 트레이 아이콘으로 다시 열 수 있습니다."
                )
            return
        event.accept()
        self.controller.quit()
