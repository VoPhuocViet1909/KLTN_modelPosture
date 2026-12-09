"""Nhập mốc đo và xem tiến độ từ camera trước đang mở."""
from PySide6.QtCore import Signal, Qt, Slot
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QVBoxLayout

from distance_ruler import MIN_CM, MAX_CM, valid_cm


def format_cm(value):
    return f"{value:g}".replace(".", ",")


class DistanceSetupDialog(QDialog):
    requested = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Hiệu chỉnh khoảng cách mắt–camera")
        self.resize(465, 340)
        self.setModal(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        label = QLabel("Hiệu chỉnh khoảng cách mắt–camera")
        label.setObjectName("sectionTitle")
        label.setWordWrap(True)
        layout.addWidget(label)
        guide = QLabel("Ngồi ở vị trí thường dùng, nhìn thẳng. Đo từ mắt đến webcam rồi nhập kết quả bằng cm.")
        guide.setWordWrap(True)
        layout.addWidget(guide)
        label = QLabel("Khoảng cách đã đo (cm)")
        self.cm = QLineEdit()
        self.cm.setPlaceholderText("Ví dụ 60 cm")
        self.cm.setAccessibleName("Khoảng cách đã đo bằng cm")
        self.cm.setMinimumHeight(44)
        self.cm.setMaxLength(12)
        label.setBuddy(self.cm)
        layout.addWidget(label)
        layout.addWidget(self.cm)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("Tiến độ lấy mẫu mắt")
        layout.addWidget(self.progress)
        self.feedback = QLabel()
        self.feedback.setTextFormat(Qt.PlainText)
        self.feedback.setWordWrap(True)
        self.feedback.setAccessibleName("Kết quả hiệu chỉnh")
        layout.addWidget(self.feedback)
        layout.addStretch(1)
        row = QHBoxLayout()
        self.cancel = QPushButton("Hủy")
        self.start = QPushButton("Bắt đầu đo")
        self.save = QPushButton("Lưu và tiếp tục")
        self.start.setObjectName("primary")
        self.save.setObjectName("primary")
        for button in (self.cancel, self.start, self.save):
            button.setMinimumHeight(44)
            row.addWidget(button)
        self.cancel.clicked.connect(self.reject)
        self.start.clicked.connect(self._start)
        self.save.clicked.connect(self._save)
        layout.addLayout(row)
        self.update_view(dict(phase="ready"))

    @Slot()
    def _start(self):
        try:
            cm = float(self.cm.text().strip().replace(",", "."))
        except ValueError:
            cm = None
        if not valid_cm(cm):
            self.feedback.setText(f"Nhập số cm từ {MIN_CM} đến {MAX_CM}. Ví dụ 60.")
            self.cm.setFocus()
            self.cm.selectAll()
            return
        self.update_view(dict(phase="collecting", progress=0))
        self.requested.emit("start", cm)

    @Slot()
    def _save(self):
        self.save.setEnabled(False)
        self.requested.emit("save", None)

    @Slot(dict)
    def update_view(self, status):
        phase = status.get("phase")
        if phase == "saved":
            self.accept()
            return
        collecting = phase == "collecting"
        result = phase == "result"
        self.progress.setVisible(collecting)
        self.progress.setValue(status.get("progress", 0))
        self.cm.setEnabled(not (collecting or result))
        self.start.setVisible(not result)
        self.start.setEnabled(not collecting)
        self.start.setText("Thử lại" if phase == "failed" else "Bắt đầu đo")
        self.save.setVisible(result)
        self.save.setEnabled(result)
        message = status.get("note", "")
        if collecting:
            message = "Giữ đầu yên và nhìn vào camera."
        elif result:
            known_cm = format_cm(status["known_cm"])
            preview = status.get("preview")
            reading = "Chưa thấy rõ mắt." if preview is None else f"Đang đo {format_cm(preview)} cm."
            message = (f"Đã hiệu chỉnh ở {known_cm} cm. Lùi ghế một chút để xem số đo tăng.\n{reading}"
                       + (f"\n{message}" if message else ""))
            if not status.get("persistent"):
                message += "\nCamera này cần đo lại khi mở lại camera."
        self.feedback.setText(message)
