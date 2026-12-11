"""Thiết lập camera tại máy. Ảnh kiểm tra chỉ nằm trong RAM."""
import os
import time

import cv2
from PySide6.QtCore import QSettings, Qt, Slot
from PySide6.QtWidgets import (QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ui import icons
from ui.bridge import Task
from ui.camera_view import FitView, _qimage
from ui.setup_view import preferences
from ui.tokens import color
from workspace_setup import now

SKIP_FRONT = ("Bạn vẫn theo dõi được cổ và lưng. Để đo lệch vai và khoảng cách tới màn hình, "
              "hãy thêm camera trước.")


def camera_index(text):
    text = text.strip()
    if not text.isdecimal() or not 0 <= int(text) <= 99:
        raise ValueError("Chọn camera từ danh sách hoặc nhập số từ 0 đến 99.")
    return int(text)


def profile_opener(role):
    """Hàm mở camera giống engine (recording/cam_profile.json của vai trò); None nếu máy chưa có profile.

    10/12/2026: xem trước bằng DSHOW nhưng engine mở bằng MSMF theo profile, mà số camera hai backend khác nhau
    (máy Việt: DSHOW 1 = Iriun, MSMF 1 = webcam) nên chọn đúng hình vẫn bị đảo camera sau bước thiết lập/thước.
    """
    try:
        from recording.capture import opener_for
        from recording.check_cams import load_profile
        cfg = load_profile().get(role)
    except Exception:                                    # thiếu gói recording hoặc profile hỏng: xem trước như cũ
        return None
    return opener_for(cfg) if cfg is not None else None


def snapshot(index, capture=None):
    if capture is None:
        backends = (cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY) if os.name == "nt" else (cv2.CAP_ANY,)
        captures = (cv2.VideoCapture(index, backend) for backend in backends)
    else:
        captures = (capture(index),)
    for cap in captures:
        try:
            if cap.isOpened():
                for _ in range(10):
                    ok, frame = cap.read()
                    if ok and frame is not None and frame.size and frame.max() >= 5:
                        return _qimage(frame)
                    time.sleep(0.06)
        finally:
            cap.release()
    raise ValueError("Chưa lấy được hình.")


class CameraSetupDialog(QDialog):
    SELECT_SIDE, CHECK_SIDE, SELECT_FRONT, CHOOSE_DISTANCE = range(4)

    def __init__(self, side, front, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Thiết lập Posture Monitor")
        self.resize(530, 570)
        self.result_values = None
        self.distance_choice = None
        self.checked_cameras = None
        self.task = None
        self.stage = self.SELECT_SIDE
        self.confirmed_side = None
        self.verified = {}

        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        body.setObjectName("root")
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        self.title = self._label(layout, "pageTitle")
        self.guide = self._label(layout)
        self.placement = QFrame()
        self.placement.setObjectName("panel")
        self.placement.setAccessibleName("Nhìn từ trên xuống: camera hông hướng vào cạnh ghế, màn hình ở trước mặt.")
        diagram = QGridLayout(self.placement)
        diagram.setContentsMargins(16, 16, 16, 16)
        diagram.setSpacing(8)
        diagram.addWidget(QLabel("Màn hình"), 0, 2, Qt.AlignCenter)
        diagram.addWidget(QLabel("↑"), 1, 2, Qt.AlignCenter)
        diagram.addWidget(QLabel("→"), 2, 1, Qt.AlignCenter)
        for col, name, icon in ((0, "Camera hông", "video"), (2, "Bạn", "user")):
            marker = QLabel()
            marker.setPixmap(icons.pixmap(icon, color("primary"), 28))
            diagram.addWidget(marker, 2, col, Qt.AlignCenter)
            diagram.addWidget(QLabel(name), 3, col, Qt.AlignCenter)
        layout.addWidget(self.placement)
        self.side = self._combo("Camera hông", side, layout)
        self.front = self._combo("Camera trước", front if front != "-1" else "0", layout)
        self.image = FitView()
        self.image.placeholder = "Chưa có ảnh kiểm tra"
        layout.addWidget(self.image, 1)
        self.feedback = self._label(layout)
        self.error = self._label(layout, "error")
        self.skip_note = self._label(layout, "note")
        self.skip_note.setText(SKIP_FRONT)
        self.skip = QPushButton("Bỏ qua")
        self.skip.setToolTip("Tiếp tục hiệu chỉnh với camera hông")
        self.skip.setMinimumHeight(44)
        self.skip.clicked.connect(lambda: self.save("-1"))
        layout.addWidget(self.skip)
        self.ruler_option = QPushButton("Hiệu chỉnh bằng thước")
        self.ruler_option.setObjectName("primary")
        self.ruler_option.clicked.connect(lambda: self._choose_distance("ruler"))
        self.default_option = QPushButton("Dùng ước lượng mặc định")
        self.default_option.clicked.connect(lambda: self._choose_distance("default"))
        for option in (self.ruler_option, self.default_option):
            option.setMinimumHeight(44)
            layout.addWidget(option)
        self.space = QWidget()
        layout.addWidget(self.space, 1)

        row = QHBoxLayout()
        self.back = QPushButton("Hủy")
        self.back.clicked.connect(self.go_back)
        row.addWidget(self.back)
        self.check = QPushButton("Kiểm tra hình")
        self.check.clicked.connect(self.preview)
        row.addWidget(self.check)
        self.next = QPushButton("Kiểm tra hình")
        self.next.setObjectName("primary")
        self.next.clicked.connect(self.advance)
        row.addWidget(self.next, 1)
        for button in (self.back, self.check, self.next):
            button.setMinimumHeight(44)
        outer.addLayout(row)
        self.render_stage()

    @staticmethod
    def _label(layout, name=""):
        label = QLabel()
        label.setObjectName(name)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        return label

    def _combo(self, name, value, layout):
        combo = QComboBox()
        combo.setAccessibleName(name)
        combo.setEditable(True)
        combo.addItems([str(index) for index in range(6)])
        combo.setCurrentText(str(value))
        combo.setMinimumHeight(44)
        combo.currentTextChanged.connect(self.render_stage)
        layout.addWidget(combo)
        return combo

    def _source(self):
        front = self.stage in (self.SELECT_FRONT, self.CHOOSE_DISTANCE)
        combo = self.front if front else self.side
        index = camera_index(combo.currentText())
        if front and index == self.confirmed_side:
            raise ValueError("Camera này đang dùng làm camera hông. Chọn camera khác hoặc bấm Bỏ qua.")
        return index

    def _image(self):
        try:
            stage = self.SELECT_FRONT if self.stage == self.CHOOSE_DISTANCE else self.stage
            return self.verified.get((stage, self._source()))
        except ValueError:
            return None

    def render_stage(self):
        selecting = self.stage == self.SELECT_SIDE
        choose_distance = self.stage == self.CHOOSE_DISTANCE
        front = self.stage in (self.SELECT_FRONT, self.CHOOSE_DISTANCE)
        image = self._image()
        self.error.clear()
        self.error.hide()
        self.title.setText(("Chọn camera hông", "Kiểm tra hình camera hông", "Thêm camera trước?",
                            "Hiệu chỉnh khoảng cách mắt–camera")[self.stage])
        self.guide.setText(
            "Chọn camera đặt bên cạnh ghế, ngang vai và nhìn nghiêng khoảng 90°. Góc này giúp theo dõi cổ và lưng."
            if not front else "Đặt camera trước ngang tầm mắt. Kiểm tra để thấy rõ mặt và cả hai vai.")
        self.placement.setVisible(selecting)
        self.space.setVisible(selecting)
        self.side.setVisible(selecting)
        if choose_distance:
            self.guide.setText("Dùng thước để đo khoảng cách thật hoặc tiếp tục với ước lượng mặc định.")
        self.front.setVisible(front and not choose_distance)
        self.image.setVisible(not selecting)
        self.ruler_option.setVisible(choose_distance)
        self.default_option.setVisible(choose_distance)
        self.image.setAccessibleName("Ảnh kiểm tra camera trước" if front else "Ảnh kiểm tra camera hông")
        self.image.set_images([image] if image is not None else [])
        self.feedback.setVisible(image is not None and not choose_distance)
        self.feedback.setText(
            "Nếu thấy rõ mặt và hai vai trong ảnh, chọn Dùng camera trước."
            if front else "Nếu thấy tai, vai và hông từ bên cạnh, chọn Hình đúng. Nếu cần chỉnh góc, chụp lại.")
        self.skip.setVisible(front and not choose_distance)
        self.skip_note.setVisible(front and not choose_distance)
        self.back.setText("Hủy" if selecting else "Chọn camera khác" if not front else "Quay lại")
        self.check.setVisible(not selecting and not choose_distance)
        self.next.setVisible(not choose_distance)
        self.check.setText("Chụp lại" if image is not None else "Kiểm tra hình")
        self.next.setText("Kiểm tra hình" if selecting else "Dùng camera trước" if front else "Hình đúng")
        self.next.setEnabled(self.task is None and (selecting or image is not None))

    def advance(self):
        if self.task is not None:
            return
        if self.stage == self.SELECT_SIDE:
            try:
                self._source()
            except ValueError as error:
                self.show_error(str(error))
                return
            self.stage = self.CHECK_SIDE
            self.render_stage()
            self.preview()
        elif self._image() is not None:
            if self.stage == self.CHECK_SIDE:
                self.confirmed_side = self._source()
                self.stage = self.SELECT_FRONT
                self.render_stage()
                self.front.setFocus()
            elif self.stage == self.SELECT_FRONT:
                self.stage = self.CHOOSE_DISTANCE
                self.render_stage()
                self.ruler_option.setFocus()

    def _choose_distance(self, choice):
        self.distance_choice = choice
        self.save(str(self._source()))

    def go_back(self):
        if self.task is not None:
            return
        if self.stage == self.SELECT_SIDE:
            self.reject()
            return
        self.stage -= 1
        self.render_stage()
        (self.side if self.stage == self.SELECT_SIDE else self.next).setFocus()

    def preview(self):
        if self.task is not None:
            return
        try:
            index = self._source()
        except ValueError as error:
            self.show_error(str(error))
            self.front.setFocus()
            return
        key = (self.stage, index)
        # Ảnh từ thiết bị được kiểm tra lại chỉ còn hợp lệ sau khi đọc thành công.
        self.verified.pop(key, None)
        self.render_stage()
        self.check.setText("Đang lấy hình…")
        for widget in (self.side, self.front, self.back, self.check, self.next, self.skip):
            widget.setEnabled(False)
        opener = profile_opener("front" if self.stage == self.SELECT_FRONT else "side")
        self.task = Task(lambda: (key, snapshot(index, opener)), self)
        self.task.done.connect(self.preview_done)
        self.task.failed.connect(self.preview_failed)
        self.task.finished.connect(self.preview_finished)
        self.task.start()

    @Slot(object)
    def preview_done(self, result):
        key, image = result
        self.verified = {k: v for k, v in self.verified.items() if k[0] != key[0]}
        self.verified[key] = image
        self.render_stage()

    @Slot(object)
    def preview_failed(self, _error):
        role = "camera trước" if self.stage == self.SELECT_FRONT else "camera hông"
        self.show_error(f"Chưa lấy được hình từ {role}. Kiểm tra kết nối, quyền camera và ứng dụng khác đang dùng camera.")
        self.check.setText("Thử lại")

    @Slot()
    def preview_finished(self):
        self.task.deleteLater()
        self.task = None
        for widget in (self.side, self.front, self.back, self.check, self.skip):
            widget.setEnabled(True)
        self.next.setEnabled(self._image() is not None)
        (self.next if self.next.isEnabled() else self.check).setFocus()

    def show_error(self, text):
        self.error.setText(text)
        self.error.show()

    def save(self, front):
        if self.task is not None or self.confirmed_side is None:
            return
        side = str(self.confirmed_side)
        settings = preferences()
        settings.setValue("side", side)
        settings.setValue("front", front)
        settings.setValue("configured", True)
        settings.sync()
        if settings.status() != QSettings.NoError:
            self.show_error("Chưa lưu được lựa chọn camera. Kiểm tra quyền ghi rồi thử lại.")
            return
        self.result_values = (side, front)
        self.checked_cameras = (side, front, now())
        self.accept()

    def reject(self):
        if self.task is None:
            super().reject()

    def closeEvent(self, event):
        if self.task is not None:
            event.ignore()
        else:
            super().closeEvent(event)
