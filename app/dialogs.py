"""업무 추가/수정, 긴급 업무, 출근 시각 수정, 미배정 업무 대화상자."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QDateTime, QTime, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from app.task_manager import ALL_DAY_EDITABLE, GOOGLE_OWNED_FIELDS, PRIORITY_LABELS, SOURCE_LABELS, STATUS_LABELS, TaskView
from app.timeutil import KST, fmt_hm, now_kst


def _qdt(dt: datetime | None) -> QDateTime:
    dt = dt or now_kst()
    return QDateTime(dt.year, dt.month, dt.day, dt.hour, dt.minute, 0)


def _pydt(qdt: QDateTime) -> datetime:
    d, t = qdt.date(), qdt.time()
    return datetime(d.year(), d.month(), d.day(), t.hour(), t.minute(), tzinfo=KST)


def _priority_combo(value: int = 3) -> QComboBox:
    combo = QComboBox()
    for key, label in PRIORITY_LABELS.items():
        combo.addItem(label, key)
    combo.setCurrentIndex(combo.findData(value))
    return combo


def _minutes_spin(value: int = 30) -> QSpinBox:
    spin = QSpinBox()
    spin.setRange(5, 1440)
    spin.setSingleStep(5)
    spin.setSuffix(" 분")
    spin.setValue(value)
    return spin


def _text(height: int = 60) -> QPlainTextEdit:
    edit = QPlainTextEdit()
    edit.setFixedHeight(height)
    return edit


class _OptionalDateTime(QWidget):
    """체크해야 값이 생기는 날짜/시각 입력."""

    def __init__(self, label: str, value: datetime | None, time_only: bool = False) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.check = QCheckBox(label)
        self.edit = QDateTimeEdit(_qdt(value))
        self.edit.setDisplayFormat("HH:mm" if time_only else "yyyy-MM-dd HH:mm")
        self.edit.setCalendarPopup(not time_only)
        self.check.setChecked(value is not None)
        self.edit.setEnabled(value is not None)
        self.check.toggled.connect(self.edit.setEnabled)
        row.addWidget(self.check)
        row.addWidget(self.edit, 1)

    def value(self) -> datetime | None:
        return _pydt(self.edit.dateTime()) if self.check.isChecked() else None


class TaskDialog(QDialog):
    """mode: add | urgent | edit"""

    def __init__(
        self,
        parent: QWidget | None,
        mode: str = "add",
        task: TaskView | None = None,
        clocked_in: bool = False,
        projects: list[str] | None = None,
    ):
        super().__init__(parent)
        self.mode = mode
        self.task = task
        self.from_google = mode == "edit" and task is not None and task.source == "google_calendar"
        self.all_day = self.from_google and task.category == "all_day"
        self.remove_requested = False
        self.setWindowTitle({"add": "업무 추가", "urgent": "긴급 업무 추가", "edit": "업무 수정"}[mode])
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        layout.addLayout(form)

        self.name = QLineEdit(task.name if task else "")
        self.name.setPlaceholderText("업무명을 입력하세요")
        self.minutes = _minutes_spin(task.minutes if task else 30)
        self.priority = _priority_combo(task.priority if task else (1 if mode == "urgent" else 3))
        self.project = self._project_combo(projects or [], task.project if task else None)
        self.memo = _text()
        if task and task.memo:
            self.memo.setPlainText(task.memo)
        form.addRow("업무명 *", self.name)
        if not self.from_google or self.all_day:
            form.addRow("예상 소요시간 *", self.minutes)
        form.addRow("우선순위", self.priority)

        if mode in ("add", "edit"):
            self.description = _text(50)
            if task and task.description:
                self.description.setPlainText(task.description)
            form.addRow("업무 설명", self.description)

        form.addRow("관련 프로젝트", self.project)

        if mode == "urgent":
            self.deadline = _OptionalDateTime("마감 시각 지정", None)
            form.addRow("마감 시각", self.deadline)
            impact = QLabel(
                "등록하면 아직 시작하지 않은 유동 업무가 뒤로 재배치됩니다.\n"
                "완료·진행 중·시간 고정 업무는 이동하지 않으며, 시간이 부족한 업무는 미배정으로 표시됩니다."
                if clocked_in
                else "출근 전입니다. 출근하면 시간표 생성 시 가장 먼저 배치됩니다."
            )
            impact.setWordWrap(True)
            impact.setStyleSheet("color:#57606a;")
            form.addRow("기존 일정 영향", impact)

        if mode == "add":
            self.fixed = _OptionalDateTime("시작 시각 고정", None)
            self.is_meeting = QCheckBox("회의/고정 일정으로 표시")
            form.addRow("고정 시각", self.fixed)
            form.addRow("", self.is_meeting)
            hint = QLabel(
                "시작 시각을 고정하지 않으면 출근 후 빈 시간에 자동 배치됩니다."
                if clocked_in
                else "출근 전입니다. 출근하면 시간표에 자동 반영됩니다."
            )
            hint.setStyleSheet("color:#57606a;")
            form.addRow("", hint)

        if mode == "edit" and task:
            self.status = QComboBox()
            for key, label in STATUS_LABELS.items():
                self.status.addItem(label, key)
            self.status.setCurrentIndex(self.status.findData(task.status))
            self.planned = _OptionalDateTime("시작 시각 직접 지정(고정)", task.start if task.locked else None)
            self.locked = QCheckBox("자동 재배치에서 제외(시간 고정)")
            self.locked.setChecked(task.locked)
            self.actual_start = _OptionalDateTime("기록", task.actual_start)
            self.actual_end = _OptionalDateTime("기록", task.actual_end)
            self.actual_notes = _text()
            self.actual_notes.setPlainText(task.actual_notes or "")
            self.result_notes = _text()
            self.result_notes.setPlainText(task.result_notes or "")
            self.delay_reason = QLineEdit(task.delay_reason or "")
            info = QLabel(
                f"출처: {SOURCE_LABELS.get(task.source, task.source)} · 현재 예정: {task.time_range}"
                + (f"\n미배정 사유: {task.unassigned_reason}" if task.unassigned_reason else "")
            )
            info.setStyleSheet("color:#57606a;")
            if self.from_google:
                info.setText(
                    f"출처: Google Calendar · 예정: {task.time_range}\n"
                    + ("업무명과 설명은 Google Calendar에서 수정하세요. 시간은 여유 시간에 배치되며 직접 고정할 수 있습니다."
                       if self.all_day else "업무명, 시간, 설명은 Google Calendar에서 수정하세요.")
                )
                self.name.setReadOnly(True)
                self.name.setStyleSheet("background:#f6f8fa; color:#57606a;")
                self.description.setReadOnly(True)
                self.description.setStyleSheet("background:#f6f8fa; color:#57606a;")
                self.status.removeItem(self.status.findData("unassigned"))
            form.addRow("", info)
            form.addRow("업무 상태", self.status)
            if not self.from_google or self.all_day:
                form.addRow("예정 시작", self.planned)
                form.addRow("", self.locked)
            form.addRow("실제 시작", self.actual_start)
            form.addRow("실제 종료", self.actual_end)
            form.addRow("실제 수행 내용", self.actual_notes)
            form.addRow("결과 및 특이사항", self.result_notes)
            form.addRow("지연 사유", self.delay_reason)

        form.addRow("메모", self.memo)

        self.error = QLabel()
        self.error.setStyleSheet("color:#c2410c;")
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("저장" if mode == "edit" else "등록")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        if mode == "edit" and task and task.template_id:
            remove = QPushButton("이 날짜에서 제거")
            remove.setToolTip("이 날짜의 업무만 목록에서 뺍니다. 반복 루틴과 기존 기록은 남습니다.")
            remove.clicked.connect(self._remove_from_day)
            layout.addWidget(remove)

    @staticmethod
    def _project_combo(projects: list[str], current: str | None) -> QComboBox:
        combo = QComboBox()
        combo.setToolTip("프로젝트 목록은 업무 루틴 관리의 프로젝트 탭에서 수정합니다.")
        combo.addItem("선택 안 함", None)
        names = []
        seen = set()
        for raw in list(projects) + ([current] if current else []):
            name = " ".join(str(raw or "").split())
            key = name.casefold()
            if not name or key in seen:
                continue
            seen.add(key)
            names.append(name)
            combo.addItem(name, name)
        wanted = " ".join(str(current or "").split())
        combo.setCurrentIndex(combo.findData(wanted) if wanted else 0)
        return combo

    def _remove_from_day(self) -> None:
        self.remove_requested = True
        QDialog.accept(self)

    def _accept(self) -> None:
        if not self.name.text().strip():
            self.error.setText("업무명을 입력하세요.")
            self.name.setFocus()
            return
        if self.mode == "edit":
            a, b = self.actual_start.value(), self.actual_end.value()
            if a and b and b < a:
                self.error.setText("실제 종료 시각이 실제 시작 시각보다 빠릅니다.")
                return
        self.accept()

    def values(self) -> dict:
        data = {
            "name": self.name.text().strip(),
            "minutes": self.minutes.value(),
            "priority": self.priority.currentData(),
            "project": self.project.currentData(),
            "memo": self.memo.toPlainText().strip() or None,
        }
        if self.mode in ("add", "edit"):
            data["description"] = self.description.toPlainText().strip() or None
        if self.mode == "urgent":
            data["deadline"] = self.deadline.value()
        if self.mode == "add":
            data["fixed_start"] = self.fixed.value()
            data["is_meeting"] = self.is_meeting.isChecked()
        return data

    def edit_fields(self) -> dict:
        """update_task 에 전달할 필드."""
        v = self.values()
        fields = {
            "task_name": v["name"],
            "estimated_minutes": v["minutes"],
            "priority": v["priority"],
            "project_name": v["project"] or "",
            "memo": v["memo"] or "",
            "description": v["description"] or "",
            "status": self.status.currentData(),
            "actual_start": self.actual_start.value(),
            "actual_end": self.actual_end.value(),
            "actual_notes": self.actual_notes.toPlainText(),
            "result_notes": self.result_notes.toPlainText(),
            "delay_reason": self.delay_reason.text(),
            "is_time_locked": self.locked.isChecked(),
        }
        planned = self.planned.value() if (not self.from_google or self.all_day) else None
        if planned:
            fields["planned_start"] = planned
            fields["is_time_locked"] = True
        if self.from_google:
            keep = GOOGLE_OWNED_FIELDS - ALL_DAY_EDITABLE if self.all_day else GOOGLE_OWNED_FIELDS
            return {k: val for k, val in fields.items() if k not in keep}
        return fields


class ClockInEditDialog(QDialog):
    def __init__(self, parent: QWidget | None, current: datetime) -> None:
        super().__init__(parent)
        self.setWindowTitle("출근 시각 수정")
        self.current = current
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.time = QTimeEdit(QTime(current.hour, current.minute))
        self.time.setDisplayFormat("HH:mm")
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("예: 출근 버튼을 늦게 누름")
        form.addRow("현재 출근 시각", QLabel(fmt_hm(current)))
        form.addRow("새 출근 시각", self.time)
        form.addRow("수정 사유 *", self.reason)
        layout.addLayout(form)
        note = QLabel("수정 이력이 기록되며, 시작 전 업무는 새 출근 시각 기준으로 다시 배치됩니다.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#57606a;")
        layout.addWidget(note)
        self.error = QLabel()
        self.error.setStyleSheet("color:#c2410c;")
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("수정")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _accept(self) -> None:
        if not self.reason.text().strip():
            self.error.setText("수정 사유를 입력하세요.")
            return
        self.accept()

    def new_time(self) -> datetime:
        t = self.time.time()
        return self.current.replace(hour=t.hour(), minute=t.minute(), second=0)


class UnassignedDialog(QDialog):
    def __init__(self, parent: QWidget | None, tasks: list[TaskView], clocked_in: bool) -> None:
        super().__init__(parent)
        self.setWindowTitle("미배정 업무")
        self.setMinimumSize(520, 320)
        layout = QVBoxLayout(self)
        if tasks:
            head = QLabel(f"시간표에 배정하지 못한 업무 {len(tasks)}건 (삭제되지 않고 보존됩니다)")
            head.setStyleSheet("font-weight:bold;")
            layout.addWidget(head)
            lst = QListWidget()
            for t in tasks:
                text = f"{t.name}  ·  예상 {t.minutes}분  ·  {PRIORITY_LABELS.get(t.priority, t.priority)}\n    사유: {t.unassigned_reason or '사유 기록 없음'}"
                item = QListWidgetItem(text)
                lst.addItem(item)
            layout.addWidget(lst)
            hint = QLabel("업무를 보류하거나 다른 업무를 완료·단축하면 다음 재배치 때 자동으로 배정됩니다.")
            hint.setWordWrap(True)
            hint.setStyleSheet("color:#57606a;")
            layout.addWidget(hint)
        else:
            msg = QLabel("현재 미배정 업무가 없습니다." + ("" if clocked_in else "\n(출근 후 시간표가 생성되면 다시 확인하세요.)"))
            msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
            msg.setStyleSheet("font-size:12pt;")
            layout.addWidget(msg, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("닫기")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
