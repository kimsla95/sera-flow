"""공통 스타일. 흰 배경, 선명한 글씨, 활성/비활성 버튼이 분명히 구분되도록 한다."""

ACCENT = "#1f6feb"
CURRENT_BG = "#e3efff"
DONE_FG = "#6a737d"
WARN = "#c2410c"
MEETING = "#7c3aed"

APP_STYLESHEET = f"""
QWidget {{
    font-family: "Malgun Gothic", "맑은 고딕", sans-serif;
    font-size: 10pt;
    color: #1b1f24;
}}
QMainWindow, QDialog, QWidget#central {{ background: #ffffff; }}
QGroupBox {{
    background: #ffffff;
    border: 1px solid #d0d7de;
    border-radius: 6px;
    margin-top: 10px;
    padding-top: 6px;
    font-weight: bold;
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; }}
QPushButton {{
    background: #ffffff;
    border: 1px solid {ACCENT};
    border-radius: 5px;
    color: {ACCENT};
    padding: 6px 12px;
    min-height: 22px;
    font-weight: bold;
}}
QPushButton:hover {{ background: #eef5ff; }}
QPushButton:pressed {{ background: #d6e6ff; }}
QPushButton#primary {{ background: {ACCENT}; color: #ffffff; }}
QPushButton#primary:hover {{ background: #1a5fd0; }}
QPushButton:disabled, QPushButton#primary:disabled {{
    background: #eceff3;
    border: 1px dashed #9aa4ae;
    color: #57606a;
    font-weight: normal;
}}
QTableWidget, QListWidget, QTextEdit, QPlainTextEdit, QLineEdit, QSpinBox, QComboBox,
QTimeEdit, QDateTimeEdit {{
    background: #ffffff;
    border: 1px solid #d0d7de;
    border-radius: 4px;
    padding: 2px 4px;
    selection-background-color: #cfe2ff;
    selection-color: #1b1f24;
}}
QHeaderView::section {{
    background: #f6f8fa;
    border: none;
    border-bottom: 1px solid #d0d7de;
    padding: 5px;
    font-weight: bold;
}}
QTabWidget::pane {{ border: 1px solid #d0d7de; background: #ffffff; }}
QTabBar::tab {{ padding: 7px 14px; background: #f6f8fa; border: 1px solid #d0d7de; border-bottom: none; }}
QTabBar::tab:selected {{ background: #ffffff; font-weight: bold; }}
QCheckBox {{ spacing: 6px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; }}
QStatusBar {{ background: #f6f8fa; }}
QToolTip {{ background: #ffffff; color: #1b1f24; border: 1px solid #d0d7de; }}
"""
