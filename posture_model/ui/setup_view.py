"""Cài đặt các tính năng tùy chọn của Desktop."""
import sqlite3
from urllib.parse import urlsplit

from PySide6.QtCore import QSettings, Qt, Slot
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
                               QTabWidget, QVBoxLayout, QWidget)

import iot_config
import research
from iot_notifier import probe
from live_stream import validate_rtsp_base
from ui.bridge import Task
from ui.tokens import labels
from ui.widgets import ConnectionDot


def preferences():
    return QSettings("KLTN", "PostureMonitor")


def media_rtsp_base(settings, server, fallback='rtsp://127.0.0.1:8554'):
    if settings.value('media_server') == str(server or '').strip().rstrip('/'):
        return str(settings.value('media_rtsp_base', fallback))
    return fallback


def validate_server(server):
    if not server:
        return ""
    try:
        u = urlsplit(server)
        u.port  # Kiểm cổng sai khi đọc thuộc tính này.
        if (u.scheme not in ("http", "https") or not u.hostname or u.username or u.password
                or u.path not in ("", "/") or u.query or u.fragment or any(c.isspace() for c in server)):
            raise ValueError()
    except ValueError:
        raise ValueError("Nhập địa chỉ máy chủ như http://127.0.0.1:8080, không kèm tài khoản hay đường dẫn.") from None
    return server.rstrip("/")


class SettingsDialog(QDialog):
    def __init__(self, server, parent=None, server_editable=True, iot=None, research_store=None, share=None):
        super().__init__(parent)
        self.research_store = research_store
        self.iot = iot
        self.iot_task = None
        self.invalidated = False
        self.server_value = None
        self.research_changed = False
        self.setWindowTitle("Cài đặt")
        self.resize(540, 480)
        outer = QVBoxLayout(self)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)

        server_panel = QWidget()
        panel = QVBoxLayout(server_panel)
        self.server_enabled = QCheckBox("Dùng máy chủ để đăng nhập và đồng bộ")
        self.server_enabled.setChecked(bool(server))
        self.server_enabled.setEnabled(server_editable)
        panel.addWidget(self.server_enabled)
        server_fields = QWidget()
        form = QFormLayout(server_fields)
        self.server = QLineEdit(server or "")
        self.server.setPlaceholderText("https://may-chu.example")
        self.server.setAccessibleName("Địa chỉ máy chủ")
        self.server.setEnabled(server_editable)
        form.addRow("Địa chỉ máy chủ", self.server)
        panel.addWidget(server_fields)
        server_fields.setVisible(bool(server))
        self.server_enabled.toggled.connect(server_fields.setVisible)
        note = QLabel("Nhập địa chỉ của tổ chức, lưu rồi chọn Đăng nhập."
                      if server_editable else "Đăng xuất để đổi địa chỉ máy chủ.")
        note.setWordWrap(True)
        form.addRow(note)
        panel.addStretch()
        self._add_tab(server_panel, "Máy chủ")

        video_panel = QWidget()
        panel = QVBoxLayout(video_panel)
        if share is not None:
            panel.addWidget(share)
            share.show()
        advanced = QCheckBox("Thiết lập địa chỉ máy chủ video")
        panel.addWidget(advanced)
        media_fields = QWidget()
        form = QFormLayout(media_fields)
        self.media_rtsp = QLineEdit(media_rtsp_base(preferences(), server))
        self.media_rtsp.setAccessibleName("Địa chỉ máy chủ video RTSP")
        form.addRow("Địa chỉ RTSP", self.media_rtsp)
        media_note = QLabel("Dùng địa chỉ video được quản trị viên cung cấp. "
                           "Sau khi lưu, mở lại Cài đặt để bắt đầu chia sẻ.")
        media_note.setWordWrap(True)
        form.addRow(media_note)
        panel.addWidget(media_fields)
        media_fields.hide()
        advanced.toggled.connect(media_fields.setVisible)
        self.server.textEdited.connect(lambda: self.media_rtsp.setText(media_rtsp_base(preferences(), self.server.text())))
        panel.addStretch()
        self._add_tab(video_panel, "Chia sẻ hình")
        self._add_tab(self._iot_panel(), "IoT")
        self._add_tab(self._research_panel(), "Nghiên cứu")

        self.error = QLabel()
        self.error.setObjectName("error")
        self.error.setWordWrap(True)
        self.error.setTextFormat(Qt.PlainText)
        outer.addWidget(self.error)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText("Lưu cài đặt")
        self.buttons.button(QDialogButtonBox.Save).setObjectName("primary")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Đóng")
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)

    def _add_tab(self, body, title):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)
        self.tabs.addTab(scroll, title)

    # ---------------------------------------------------------------- thiết bị IoT
    def _iot_panel(self):
        t = labels()["iot"]
        cfg = iot_config.load()
        card = QFrame()
        card.setObjectName("panel")
        lay = QVBoxLayout(card)
        heading = QLabel(t["title"])
        heading.setObjectName("sectionTitle")
        lay.addWidget(heading)
        self.iot_help_button = QPushButton(t["help_show"])
        self.iot_help_button.setCheckable(True)
        self.iot_help_button.setMinimumHeight(44)
        lay.addWidget(self.iot_help_button, 0, Qt.AlignLeft)
        self.iot_help = QLabel(t["help_steps"])
        self.iot_help.setTextFormat(Qt.PlainText)
        self.iot_help.setWordWrap(True)
        self.iot_help.hide()
        lay.addWidget(self.iot_help)

        def toggle_help(visible):
            self.iot_help.setVisible(visible)
            self.iot_help_button.setText(t["help_hide"] if visible else t["help_show"])

        self.iot_help_button.toggled.connect(toggle_help)
        note = QLabel(t["note"])
        note.setObjectName("note")
        note.setWordWrap(True)
        self.iot_enabled = QCheckBox(t["enable"])
        self.iot_enabled.setChecked(cfg["enabled"])
        lay.addWidget(self.iot_enabled)
        details = QWidget()
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.addWidget(note)
        lay.addWidget(details)
        details.setVisible(cfg["enabled"])
        self.iot_enabled.toggled.connect(details.setVisible)
        form = QFormLayout()
        self.iot_url = QLineEdit(cfg["url"])
        self.iot_url.setAccessibleName(t["url"])
        self.iot_key = QLineEdit(cfg["key"])
        self.iot_key.setEchoMode(QLineEdit.Password)
        self.iot_key.setAccessibleName(t["key"])
        self.iot_key.setPlaceholderText(t["key_hint"])
        form.addRow(t["url"], self.iot_url)
        form.addRow(t["key"], self.iot_key)
        details_layout.addLayout(form)
        self.iot_mute = QCheckBox(t["mute_pc"])
        self.iot_mute.setChecked(cfg["mute_pc_beep"])
        details_layout.addWidget(self.iot_mute)
        row = QHBoxLayout()
        self.iot_test = QPushButton(t["test"])
        self.iot_test.clicked.connect(lambda: self.iot_probe(True))
        self.iot_dot = ConnectionDot()
        row.addWidget(self.iot_test)
        row.addWidget(self.iot_dot, 1)
        details_layout.addLayout(row)
        self.iot_dot.dot.setPixmap(ConnectionDot._dot("lost"))
        self.iot_dot.text.setText(t["idle"])
        self.iot_dot.text.setWordWrap(True)
        for w in (self.iot_url, self.iot_key):
            w.textChanged.connect(self.iot_reset_status)
        lay.addStretch()
        return card

    # ---------------------------------------------------------------- tham gia nghiên cứu
    def _research_panel(self):
        card = QFrame()
        card.setObjectName("panel")
        lay = QVBoxLayout(card)
        heading = QLabel("Tham gia nghiên cứu")
        heading.setObjectName("sectionTitle")
        lay.addWidget(heading)
        note = QLabel(research.DESCRIPTION)
        note.setObjectName("note")
        note.setWordWrap(True)
        cur = self.research_store.get() if self.research_store is not None else dict(enabled=False, code=None)
        self.research_enabled = QCheckBox("Tham gia nghiên cứu")
        self.research_enabled.setChecked(cur["enabled"])
        self.research_code = QLineEdit(cur["code"] or "")
        self.research_code.setPlaceholderText("P04")
        self.research_code.setMaxLength(3)
        self.research_code.setAccessibleName("Mã nghiên cứu, dạng P và hai chữ số")
        lay.addWidget(self.research_enabled)
        details = QWidget()
        form = QFormLayout(details)
        form.addRow(note)
        form.addRow("Mã nghiên cứu", self.research_code)
        lay.addWidget(details)
        details.setVisible(cur["enabled"])
        self.research_enabled.toggled.connect(details.setVisible)
        if self.research_store is not None:
            restart = QLabel("Khi lưu thay đổi nghiên cứu, ứng dụng sẽ hiệu chỉnh lại để bắt đầu phiên mới.")
            restart.setObjectName("note")
            restart.setWordWrap(True)
            lay.addWidget(restart)
        else:
            self.research_enabled.setEnabled(False)
            self.research_code.setEnabled(False)
            hint = QLabel("Đăng nhập trước để bật. Lựa chọn được lưu riêng cho từng tài khoản và máy chủ.")
            hint.setObjectName("note")
            hint.setWordWrap(True)
            lay.addWidget(hint)
        lay.addStretch()
        return card

    def research_values(self):
        """(enabled, code) hoặc ném ValueError nếu bật mà mã sai dạng. Không có store thì không đổi gì (None)."""
        if self.research_store is None:
            return None
        enabled = self.research_enabled.isChecked()
        if not enabled:
            return False, self.research_store.get()["code"]
        code = self.research_code.text().strip().upper()
        if not research.valid_code(code):
            raise ValueError("Mã nghiên cứu có dạng P và hai chữ số, ví dụ P04.")
        return enabled, code

    def iot_values(self):
        cfg = iot_config.load()
        if not self.iot_enabled.isChecked():
            return dict(cfg, enabled=False)
        url = self.iot_url.text().strip()
        norm = iot_config.normalize_url(url) if url else iot_config.DEFAULTS["url"]
        if norm is None:
            raise ValueError(labels()["iot"]["bad_url"])
        cfg.update(enabled=True, url=norm, key=self.iot_key.text().strip(),
                   mute_pc_beep=self.iot_mute.isChecked())
        return cfg

    def iot_reset_status(self):
        if self.iot_task is None or not self.iot_task.isRunning():
            self.iot_dot.dot.setPixmap(ConnectionDot._dot("lost"))
            self.iot_dot.text.setText(labels()["iot"]["idle"])

    def iot_probe(self, test):
        """Kiểm tra thiết bị (và phát âm thử nếu test) ở luồng nền; kết quả chỉ hiện ở dòng trạng thái, không bật hộp thoại."""
        if self._busy():
            return
        try:
            cfg = self.iot_values()
        except ValueError as e:
            self.iot_dot.text.setText(str(e))
            return
        self.iot_test.setEnabled(False)
        self.iot_test.setText(labels()["iot"]["testing"])
        self.iot_task = Task(lambda: probe(cfg["url"], cfg["key"], test=test), self)
        self.iot_task.done.connect(self.iot_show)
        self.iot_task.finished.connect(self.iot_probe_finished)
        self.iot_task.start()

    @Slot(object)
    def iot_show(self, r):
        t = labels()["iot"]
        if r["ok"]:
            info = r["info"]
            detail = t["info"].format(fw="v" + str(info.get("fw", "?")), rssi=info.get("rssi", "?"))
            text = f"{t['tested'] if r['tested'] else t['connected']} · {detail}"
        else:
            text = t["bad_key"] if r["error"] == "BAD_KEY" else t["unreachable"]
        self.iot_dot.dot.setPixmap(ConnectionDot._dot("ok" if r["ok"] else "lost"))
        self.iot_dot.text.setText(text)

    @Slot()
    def iot_probe_finished(self):
        self.iot_task.deleteLater()
        self.iot_task = None
        self.iot_test.setEnabled(True)
        self.iot_test.setText(labels()["iot"]["test"])
        if self.invalidated:
            self.reject()

    def _busy(self):
        return self.iot_task is not None

    def invalidate(self):
        self.invalidated = True
        self.reject()

    def save(self):
        if self.invalidated or self._busy():
            return
        try:
            server = validate_server(self.server.text().strip()) if self.server_enabled.isChecked() else ""
            if self.server_enabled.isChecked() and not server:
                raise ValueError("Nhập địa chỉ máy chủ để bật đăng nhập và đồng bộ.")
        except ValueError as e:
            self.tabs.setCurrentIndex(0)
            self.error.setText(str(e))
            return
        try:
            rtsp = validate_rtsp_base(self.media_rtsp.text().strip())
        except ValueError as e:
            self.tabs.setCurrentIndex(1)
            self.error.setText(str(e))
            return
        try:
            iot_cfg = self.iot_values()
        except ValueError as e:
            self.tabs.setCurrentIndex(2)
            self.error.setText(str(e))
            return
        try:
            research_vals = self.research_values()
        except ValueError as e:
            self.tabs.setCurrentIndex(3)
            self.error.setText(str(e))
            return
        settings = preferences()
        settings.setValue("server", server)
        settings.setValue('media_server', server)
        settings.setValue('media_rtsp_base', rtsp)
        settings.sync()
        if settings.status() != QSettings.NoError:
            self.error.setText("Không lưu được thiết lập. Kiểm tra quyền ghi của tài khoản Windows rồi thử lại.")
            return
        iot_changed = iot_cfg != iot_config.load()
        if iot_changed and not iot_config.save(iot_cfg):
            self.error.setText(labels()["iot"]["save_failed"])
            return
        if research_vals is not None:
            try:
                current = self.research_store.get()
                self.research_changed = research_vals != (current["enabled"], current["code"])
                if self.research_changed:
                    self.research_store.save(*research_vals)
            except (ValueError, sqlite3.Error) as e:
                self.tabs.setCurrentIndex(3)
                self.error.setText(f"Không lưu được chế độ nghiên cứu: {e}")
                return
        if iot_changed and self.iot is not None:
            self.iot.apply(iot_cfg)                  # áp dụng ngay, không cần khởi động lại
        self.server_value = server
        self.accept()

    def reject(self):
        if not self._busy():
            super().reject()

    def closeEvent(self, event):
        if self._busy():
            event.ignore()
        else:
            super().closeEvent(event)
