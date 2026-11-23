"""업무 루틴 관리. Daily / Weekly / Monthly 를 나눠 추가, 수정, 끄기, 삭제한다."""
from __future__ import annotations

from datetime import datetime, timedelta

from PySide6.QtCore import QTime, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from app.task_manager import PRIORITY_LABELS, TaskError, TaskManager
from database.db import DEFAULT_TEMPLATES

CATEGORIES = [
    ("routine", "일반 루틴"),
    ("focus", "집중 업무(시간 부족 시 자동 단축)"),
    ("lunch", "점심시간(시각 고정)"),
    ("wrapup", "업무 정리(항상 마지막)"),
]
WEEKDAYS = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"]
MODES = {
    "daily": [("relative", "출근 후"), ("fixed", "시각 고정")],
    "weekly": [("flex", "유동 배치"), ("fixed", "시각 고정"), ("relative", "출근 후")],
    "monthly": [("flex", "유동 배치"), ("fixed", "시각 고정")],
}


def _time_edit(minutes: int) -> QTimeEdit:
    edit = QTimeEdit(QTime(min(int(minutes) // 60, 23), int(minutes) % 60))
    edit.setDisplayFormat("HH:mm")
    return edit


class RoutineSettingsDialog(QDialog):
    saved = Signal()

    def __init__(self, manager: TaskManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.manager = manager
        self.setWindowTitle("업무 루틴 관리")
        self.resize(1180, 620)
        self.setMinimumSize(980, 480)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "매일, 매주, 매월 반복할 업무를 관리합니다. "
            "'출근 후'는 출근 시각 기준이고, '시각 고정'은 하루 중 시각입니다. "
            "점심시간은 11:30~12:30 고정입니다. "
            "목요일 주간보고처럼 시각을 고정한 업무는 회의와 겹쳐도 시각을 옮기지 않고 충돌로 표시합니다. "
            "이미 만든 업무 기록은 루틴을 고쳐도 완료분이 바뀌지 않습니다."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        top = QHBoxLayout()
        top.addWidget(QLabel("일정 운영 시간"))
        self.workday = QSpinBox()
        self.workday.setRange(60, 960)
        self.workday.setSingleStep(30)
        self.workday.setSuffix(" 분")
        self.workday.setValue(manager.workday_minutes())
        top.addWidget(self.workday)
        self.workday_hint = QLabel()
        top.addWidget(self.workday_hint)
        top.addSpacing(16)
        top.addWidget(QLabel("미리보기 출근 시각"))
        self.preview_start = QTimeEdit(QTime(9, 0))
        self.preview_start.setDisplayFormat("HH:mm")
        top.addWidget(self.preview_start)
        top.addStretch(1)
        layout.addLayout(top)

        self.tabs = QTabWidget()
        self.table = self._make_table(["사용", "업무명", "시작 기준", "시작 시각", "소요(분)", "예시", "우선순위", "분류", "설명"])
        self.weekly_table = self._make_table(["사용", "업무명", "요일", "시작 기준", "시작 시각", "소요(분)", "예시", "우선순위", "설명"])
        self.monthly_table = self._make_table(["사용", "업무명", "날짜", "시작 기준", "시작 시각", "소요(분)", "예시", "우선순위", "설명"])
        self.tabs.addTab(self._tab(self.table, "daily"), "Daily 매일")
        self.tabs.addTab(self._tab(self.weekly_table, "weekly"), "Weekly 매주")
        self.tabs.addTab(self._tab(self.monthly_table, "monthly"), "Monthly 매월")
        self.tabs.addTab(self._project_tab(), "프로젝트")
        layout.addWidget(self.tabs, 1)

        self.warnings = QLabel()
        self.warnings.setWordWrap(True)
        self.warnings.setStyleSheet("color:#c2410c;")
        layout.addWidget(self.warnings)

        row = QHBoxLayout()
        add = QPushButton("루틴 추가")
        remove = QPushButton("선택 삭제")
        restore = QPushButton("매일 루틴 기본값")
        add.clicked.connect(self._add_current)
        remove.clicked.connect(self._remove_current)
        restore.clicked.connect(self._restore_daily_defaults)
        row.addWidget(add)
        row.addWidget(remove)
        row.addWidget(restore)
        row.addStretch(1)
        self.apply_today = QCheckBox("오늘 시간표에도 바로 적용 (완료·직접 수정한 업무는 유지)")
        self.apply_today.setChecked(True)
        row.addWidget(self.apply_today)
        save = QPushButton("저장")
        save.setObjectName("primary")
        close = QPushButton("닫기")
        save.clicked.connect(self._save)
        close.clicked.connect(self.reject)
        self.btn_save = save
        row.addWidget(save)
        row.addWidget(close)
        layout.addLayout(row)

        self.workday.valueChanged.connect(self._refresh)
        self.preview_start.timeChanged.connect(self._refresh)
        for tpl in manager.templates():
            self._add_row(dict(tpl))
        self._refresh()

    def _make_table(self, headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = table.horizontalHeader()
        for col in range(len(headers)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(1, 220)
        return table

    def _tab(self, table: QTableWidget, kind: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        note = {
            "daily": "출근할 때마다 만듭니다. 예: 출근 후 30분, 11:30 고정.",
            "weekly": "그 요일에 출근하면 만듭니다. 시각이 없으면 빈 시간에 유동 배치합니다.",
            "monthly": "매월 그 날짜에 만듭니다. 그 달에 없는 날짜(예: 2월 31일)는 만들지 않고 안내만 합니다.",
        }[kind]
        label = QLabel(note)
        label.setStyleSheet("color:#57606a;")
        layout.addWidget(label)
        layout.addWidget(table)
        page.setProperty("recurrence", kind)
        return page

    def _project_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        note = QLabel("업무 추가 화면의 '관련 프로젝트' 드롭다운에 이 목록이 나옵니다. 이름은 더블클릭으로 고칠 수 있습니다.")
        note.setStyleSheet("color:#57606a;")
        layout.addWidget(note)
        add_row = QHBoxLayout()
        self.project_name = QLineEdit()
        self.project_name.setPlaceholderText("프로젝트 이름")
        add_btn = QPushButton("추가")
        add_btn.clicked.connect(self._add_project)
        self.project_name.returnPressed.connect(self._add_project)
        add_row.addWidget(self.project_name, 1)
        add_row.addWidget(add_btn)
        layout.addLayout(add_row)
        self.project_list = QListWidget()
        for name in self.manager.db.project_names():
            self._append_project(name)
        layout.addWidget(self.project_list, 1)
        buttons = QHBoxLayout()
        remove = QPushButton("선택 삭제")
        up = QPushButton("위로")
        down = QPushButton("아래로")
        remove.clicked.connect(self._remove_project)
        up.clicked.connect(lambda: self._move_project(-1))
        down.clicked.connect(lambda: self._move_project(1))
        buttons.addWidget(remove)
        buttons.addWidget(up)
        buttons.addWidget(down)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        return page

    def _append_project(self, name: str) -> None:
        item = QListWidgetItem(name)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        self.project_list.addItem(item)

    def _add_project(self) -> None:
        name = " ".join(self.project_name.text().split())
        if not name:
            return
        existing = {self.project_list.item(i).text().casefold() for i in range(self.project_list.count())}
        if name.casefold() in existing:
            self.project_name.clear()
            return
        self._append_project(name)
        self.project_name.clear()

    def _remove_project(self) -> None:
        row = self.project_list.currentRow()
        if row >= 0:
            self.project_list.takeItem(row)

    def _move_project(self, delta: int) -> None:
        row = self.project_list.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= self.project_list.count():
            return
        item = self.project_list.takeItem(row)
        self.project_list.insertItem(target, item)
        self.project_list.setCurrentRow(target)

    def project_names(self) -> list[str]:
        return [self.project_list.item(i).text() for i in range(self.project_list.count())]

    def _current_table(self) -> QTableWidget | None:
        tables = [self.table, self.weekly_table, self.monthly_table]
        index = self.tabs.currentIndex()
        if index < 0 or index >= len(tables):
            return None
        return tables[index]

    def _kind_of(self, table: QTableWidget) -> str:
        return ["daily", "weekly", "monthly"][[self.table, self.weekly_table, self.monthly_table].index(table)]

    def _add_current(self) -> None:
        table = self._current_table()
        if table is None:
            self.tabs.setCurrentIndex(0)
            table = self.table
        kind = self._kind_of(table)
        self._add_row({
            "id": None, "task_name": "새 루틴", "description": "", "duration_minutes": 30,
            "relative_start_offset": 0, "priority": 3, "category": "routine", "enabled": 1,
            "start_mode": "relative" if kind == "daily" else "flex", "recurrence": kind,
            "weekday": 0, "month_day": 1, "memo": "",
        })

    def _add_row(self, data: dict) -> None:
        kind = data.get("recurrence") or "daily"
        table = {"daily": self.table, "weekly": self.weekly_table, "monthly": self.monthly_table}[kind]
        row = table.rowCount()
        table.insertRow(row)
        enabled = QCheckBox()
        enabled.setChecked(bool(data.get("enabled", 1)))
        holder = QWidget()
        holder_layout = QHBoxLayout(holder)
        holder_layout.setContentsMargins(8, 0, 0, 0)
        holder_layout.addWidget(enabled)
        holder.setProperty("template_id", data.get("id"))
        name = QLineEdit(data.get("task_name") or "")
        name.setMinimumWidth(180)
        mode = QComboBox()
        for key, label in MODES[kind]:
            mode.addItem(label, key)
        mode.setCurrentIndex(max(0, mode.findData(data.get("start_mode") or MODES[kind][0][0])))
        when = _time_edit(int(data.get("relative_start_offset") or 0))
        duration = QSpinBox()
        duration.setRange(5, 1440)
        duration.setSingleStep(5)
        duration.setSuffix(" 분")
        duration.setValue(max(5, int(data.get("duration_minutes") or 30)))
        preview = QLabel()
        priority = QComboBox()
        for key, label in PRIORITY_LABELS.items():
            priority.addItem(label, key)
        priority.setCurrentIndex(max(0, priority.findData(int(data.get("priority") or 3))))

        widgets: list[tuple[int, QWidget]] = [(0, holder), (1, name)]
        col = 2
        if kind == "weekly":
            weekday = QComboBox()
            for index, label in enumerate(WEEKDAYS):
                weekday.addItem(label, index)
            weekday.setCurrentIndex(max(0, int(data.get("weekday") or 0)))
            widgets.append((col, weekday))
            col += 1
        elif kind == "monthly":
            month_day = QSpinBox()
            month_day.setRange(1, 31)
            month_day.setSuffix(" 일")
            month_day.setValue(int(data.get("month_day") or 1))
            widgets.append((col, month_day))
            col += 1
        widgets += [(col, mode), (col + 1, when), (col + 2, duration), (col + 3, preview), (col + 4, priority)]
        col += 5
        if kind == "daily":
            category = QComboBox()
            for key, label in CATEGORIES:
                category.addItem(label, key)
            category.blockSignals(True)
            category.setCurrentIndex(max(0, category.findData(data.get("category") or "routine")))
            category.blockSignals(False)
            widgets.append((col, category))
            col += 1
            category.currentIndexChanged.connect(self._on_daily_category)
        desc = QLineEdit(data.get("description") or "")
        widgets.append((col, desc))
        for index, widget in widgets:
            table.setCellWidget(row, index, widget)
        enabled.toggled.connect(self._refresh)
        name.textChanged.connect(self._refresh)
        mode.currentIndexChanged.connect(self._refresh)
        when.timeChanged.connect(self._refresh)
        duration.valueChanged.connect(self._refresh)
        priority.currentIndexChanged.connect(self._refresh)
        desc.textChanged.connect(self._refresh)
        if kind == "weekly":
            table.cellWidget(row, 2).currentIndexChanged.connect(self._refresh)
        elif kind == "monthly":
            table.cellWidget(row, 2).valueChanged.connect(self._refresh)
        self._refresh()

    def _on_daily_category(self) -> None:
        category = self.sender()
        for row in range(self.table.rowCount()):
            if self.table.cellWidget(row, 7) is not category:
                continue
            if category is not None and category.currentData() == "lunch":
                mode = self.table.cellWidget(row, 2)
                mode.setCurrentIndex(max(0, mode.findData("fixed")))
                self.table.cellWidget(row, 3).setTime(QTime(11, 30))
                self.table.cellWidget(row, 4).setValue(60)
            break
        self._refresh()

    def _remove_current(self) -> None:
        table = self._current_table()
        if table is None:
            return
        row = table.currentRow()
        if row < 0:
            QMessageBox.information(self, "업무 루틴 관리", "삭제할 루틴을 선택하세요.")
            return
        name = table.cellWidget(row, 1).text()
        if QMessageBox.question(
            self, "업무 루틴 관리", f"'{name}' 루틴을 삭제할까요?\n이미 만들어진 업무 기록은 삭제되지 않습니다."
        ) != QMessageBox.StandardButton.Yes:
            return
        table.removeRow(row)
        self._refresh()

    def _restore_daily_defaults(self) -> None:
        if QMessageBox.question(
            self, "업무 루틴 관리", "매일 루틴 표를 기본 출근 루틴으로 바꿀까요? 저장 전까지 반영되지 않습니다."
        ) != QMessageBox.StandardButton.Yes:
            return
        existing = [item["id"] for item in self._rows(self.table) if item["id"]]
        self.table.setRowCount(0)
        for index, (name, desc, minutes, offset, priority, category, start_mode) in enumerate(DEFAULT_TEMPLATES):
            self._add_row({
                "id": existing[index] if index < len(existing) else None, "task_name": name, "description": desc,
                "duration_minutes": minutes, "relative_start_offset": offset, "priority": priority,
                "category": category, "start_mode": start_mode, "recurrence": "daily", "enabled": 1,
            })
        self.workday.setValue(480)

    def _rows(self, table: QTableWidget) -> list[dict]:
        kind = self._kind_of(table)
        out = []
        for row in range(table.rowCount()):
            holder = table.cellWidget(row, 0)
            if holder is None:
                continue
            col = 2
            weekday = None
            month_day = None
            if kind == "weekly":
                weekday = table.cellWidget(row, col).currentData()
                col += 1
            elif kind == "monthly":
                month_day = table.cellWidget(row, col).value()
                col += 1
            mode = table.cellWidget(row, col).currentData()
            clock = table.cellWidget(row, col + 1).time()
            category = table.cellWidget(row, col + 5).currentData() if kind == "daily" else "routine"
            desc_col = col + 6 if kind == "daily" else col + 5
            out.append({
                "id": holder.property("template_id"),
                "enabled": holder.findChild(QCheckBox).isChecked(),
                "task_name": table.cellWidget(row, 1).text(),
                "start_mode": mode,
                "relative_start_offset": clock.hour() * 60 + clock.minute(),
                "duration_minutes": table.cellWidget(row, col + 2).value(),
                "priority": table.cellWidget(row, col + 4).currentData(),
                "category": category or "routine",
                "description": table.cellWidget(row, desc_col).text(),
                "recurrence": kind,
                "weekday": weekday,
                "month_day": month_day,
                "memo": "",
                "sort_order": row,
                "_ref_date": self.manager.today(),
            })
        return out

    def items(self) -> list[dict]:
        rows = []
        order = 0
        for table in (self.table, self.weekly_table, self.monthly_table):
            for item in self._rows(table):
                item["sort_order"] = order
                order += 1
                rows.append(item)
        return rows

    def _refresh(self) -> None:
        minutes = self.workday.value()
        self.workday_hint.setText(f"(= {minutes // 60}시간 {minutes % 60:02d}분, 점심 포함)")
        base_clock = self.preview_start.time()
        base = datetime(2000, 1, 1, base_clock.hour(), base_clock.minute())
        for table in (self.table, self.weekly_table, self.monthly_table):
            kind = self._kind_of(table)
            for row in range(table.rowCount()):
                col = 3 if kind == "daily" else 4
                mode_widget = table.cellWidget(row, col - 1)
                time_widget = table.cellWidget(row, col)
                preview = table.cellWidget(row, col + 2)
                if mode_widget is None or preview is None:
                    continue
                mode = mode_widget.currentData()
                time_widget.setEnabled(mode != "flex")
                if mode == "flex":
                    preview.setText("유동 배치")
                    continue
                start_minutes = time_widget.time().hour() * 60 + time_widget.time().minute()
                start = datetime(2000, 1, 1) + timedelta(minutes=start_minutes) if mode == "fixed" else base + timedelta(minutes=start_minutes)
                end = start + timedelta(minutes=table.cellWidget(row, col + 1).value())
                prefix = "고정 " if mode == "fixed" else ""
                preview.setText(f"{prefix}{start:%H:%M} ~ {end:%H:%M}")
        errors, warnings = self.manager.validate_templates(
            self.items(), minutes, base_clock.hour() * 60 + base_clock.minute()
        )
        end_time = base + timedelta(minutes=minutes)
        lines = [f"일정 운영 종료 예시: {end_time:%H:%M}"]
        lines += [f"오류: {e}" for e in errors] + [f"주의: {w}" for w in warnings]
        self.warnings.setText("\n".join(lines))
        self.btn_save.setEnabled(not errors)

    def _save(self) -> None:
        try:
            self.manager.db.save_projects(self.project_names())
            self.manager.save_templates(self.items(), self.workday.value())
            changed = self.manager.apply_templates_today() if self.apply_today.isChecked() else 0
            self.manager.ensure_due()
        except TaskError as exc:
            QMessageBox.warning(self, "업무 루틴 관리", str(exc))
            return
        message = "루틴을 저장했습니다. 다음 출근과 해당 날짜부터 적용됩니다."
        if self.apply_today.isChecked():
            message += f"\n오늘 반영한 업무: {changed}건"
        QMessageBox.information(self, "업무 루틴 관리", message)
        self.saved.emit()
        self.accept()
