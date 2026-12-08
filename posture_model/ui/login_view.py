"""Màn đăng nhập: email, mật khẩu, "Ghi nhớ đăng nhập", "Dùng không đăng nhập". Lỗi nói rõ chuyện gì và cách xử lý."""
import os
import urllib.parse

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from ui.widgets import PlumbLine


class LoginView(QFrame):
    loginRequested = Signal(str, str, bool, str)  # email, mật khẩu, ghi nhớ, mã xác thực
    localRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 20)
        lay.setSpacing(8)

        self.plumb = PlumbLine(84)
        self.plumb.set_state("GOOD")
        lay.addWidget(self.plumb, 0, Qt.AlignHCenter)
        title = QLabel("Đăng nhập")
        title.setObjectName("pageTitle")
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)
        intro = QLabel("Đăng nhập để đồng bộ thói quen ngồi và xem lại trên web.")
        intro.setObjectName("note")
        intro.setAlignment(Qt.AlignCenter)
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.server = QLabel("")
        self.server.setObjectName("note")
        self.server.setAlignment(Qt.AlignCenter)
        self.server.setWordWrap(True)
        lay.addWidget(self.server)
        lay.addSpacing(10)

        lay.addWidget(self._label("Email"))
        self.email = QLineEdit()
        self.email.setPlaceholderText("ban@congty.vn")
        self.email.setAccessibleName("Email")
        self.email.setMinimumHeight(44)
        lay.addWidget(self.email)
        lay.addSpacing(4)
        lay.addWidget(self._label("Mật khẩu"))
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setAccessibleName("Mật khẩu")
        self.password.setMinimumHeight(44)
        lay.addWidget(self.password)
        lay.addSpacing(4)
        self.code_label = self._label("Mã xác thực hoặc mã dự phòng")
        self.code = QLineEdit()
        self.code.setMinimumHeight(44)
        self.code.setMaxLength(43)
        self.code.setAccessibleName(self.code_label.text())
        self.code_label.setBuddy(self.code)
        lay.addWidget(self.code_label)
        lay.addWidget(self.code)
        self.set_factor_required(False)
        self.remember = QCheckBox("Ghi nhớ đăng nhập")
        self.remember.setChecked(True)
        lay.addWidget(self.remember)

        self.info = QLabel("")
        self.info.setObjectName("note")
        self.info.setWordWrap(True)
        self.info.hide()
        lay.addWidget(self.info)
        self.error = QLabel("")
        self.error.setObjectName("error")
        self.error.setWordWrap(True)
        self.error.setAccessibleName("Lỗi đăng nhập")
        self.error.hide()
        lay.addWidget(self.error)

        self.btn_login = QPushButton("Đăng nhập")
        self.btn_login.setObjectName("primary")
        self.btn_login.setMinimumHeight(44)
        self.btn_login.setDefault(True)
        self.btn_login.clicked.connect(self._submit)
        lay.addWidget(self.btn_login)
        self.account_links = []
        dashboard = self._dashboard_origin()
        if dashboard:
            links = QHBoxLayout()
            for label, path in (("Tạo tài khoản", "/auth/register"), ("Quên mật khẩu?", "/auth/forgot")):
                button = QPushButton(label)
                button.setMinimumHeight(44)
                button.setObjectName("link")
                button.clicked.connect(lambda checked=False, url=dashboard + path: self._open_account_page(url))
                links.addWidget(button)
                self.account_links.append(button)
            lay.addLayout(links)

        self.btn_local = QPushButton("Dùng không đăng nhập")
        self.btn_local.setObjectName("link")
        self.btn_local.setMinimumHeight(44)
        self.btn_local.setToolTip("Chỉ nhắc tư thế tại chỗ, không gửi dữ liệu lên máy chủ")
        self.btn_local.clicked.connect(self.localRequested)
        lay.addWidget(self.btn_local, 0, Qt.AlignHCenter)
        local_note = QLabel("Dùng không đăng nhập: chỉ nhắc tại máy, không gửi dữ liệu lên máy chủ.")
        local_note.setObjectName("note")
        local_note.setWordWrap(True)
        lay.addWidget(local_note)
        lay.addStretch(1)

        self.email.returnPressed.connect(self.password.setFocus)
        self.password.returnPressed.connect(self._submit)
        self.setTabOrder(self.email, self.password)
        self.code.returnPressed.connect(self._submit)
        self.email.textChanged.connect(lambda _text: self.set_factor_required(False))
        self.setTabOrder(self.password, self.code)
        self.setTabOrder(self.code, self.remember)
        self.setTabOrder(self.remember, self.btn_login)
        previous = self.btn_login
        for button in self.account_links:
            self.setTabOrder(previous, button)
            previous = button
        self.setTabOrder(previous, self.btn_local)

    @staticmethod
    def _dashboard_origin():
        try:
            url = urllib.parse.urlsplit(os.getenv("POSTURE_DASHBOARD_URL", "").strip())
            if url.hostname and not url.username and not url.password:
                allowed = url.scheme == "https" or (url.scheme == "http" and url.hostname == "localhost")
                if allowed and (url.port is None or 0 < url.port <= 65535):
                    return urllib.parse.urlunsplit((url.scheme, url.netloc, "", "", ""))
        except ValueError:
            pass
        return ""

    def _open_account_page(self, url):
        if not QDesktopServices.openUrl(QUrl(url)):
            self.show_error("Không mở được Dashboard. Vui lòng thử lại.")

    @staticmethod
    def _label(text):
        lb = QLabel(text)
        lb.setObjectName("note")
        return lb

    def _submit(self):
        email, pw = self.email.text().strip(), self.password.text()
        self._mark_invalid(self.email, not email)
        self._mark_invalid(self.password, not pw)
        if not email or not pw:
            self.show_error("Nhập email và mật khẩu để đăng nhập.")
            (self.email if not email else self.password).setFocus()
            return
        self.show_error("")
        code = self.code.text().strip() if not self.code.isHidden() else ""
        if not self.code.isHidden() and not code:
            self.show_error("Nhập mã xác thực hoặc mã dự phòng.")
            self.code.setFocus()
            return
        self.loginRequested.emit(email, pw, self.remember.isChecked(), code)

    def set_factor_required(self, required):
        self.code.clear()
        self.code_label.setVisible(required)
        self.code.setVisible(required)
        if required:
            self.code.setFocus()

    @staticmethod
    def _mark_invalid(edit, bad):
        edit.setProperty("invalid", bool(bad))
        edit.style().unpolish(edit)
        edit.style().polish(edit)

    # ---------------------------------------------------------------- điều khiển từ controller
    def set_server(self, base_url):
        host = urllib.parse.urlsplit(base_url or "").netloc
        self.server.setText(f"Máy chủ: {host}" if host else "Chưa cấu hình địa chỉ máy chủ")

    def show_error(self, msg):
        self.error.setText(msg)
        self.error.setVisible(bool(msg))
        if msg:
            self.info.hide()

    def show_info(self, msg):
        """Thông báo trung tính (ví dụ 'Đã đăng xuất'), không tô màu lỗi."""
        self.info.setText(msg)
        self.info.setVisible(bool(msg))
        if msg:
            self.error.hide()

    def set_busy(self, busy, text="Đang đăng nhập…"):
        for w in (self.email, self.password, self.code, self.remember, self.btn_local, *self.account_links):
            w.setEnabled(not busy)
        self.btn_login.setEnabled(not busy)
        self.btn_login.setText(text if busy else "Đăng nhập")

    def prefill(self, email):
        if email:
            self.email.setText(email)

    def reset(self):
        """Xóa mật khẩu khi quay về màn đăng nhập (không giữ mật khẩu trong widget)."""
        self.password.clear()
        self.set_factor_required(False)
        self._mark_invalid(self.email, False)
        self._mark_invalid(self.password, False)
        self.set_busy(False)
        (self.password if self.email.text() else self.email).setFocus()
