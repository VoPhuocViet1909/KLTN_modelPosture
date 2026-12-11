"""Cửa sổ co giãn. Hai trang: Đăng nhập (LoginView) và Trạng thái (minh họa tư thế, nhãn trạng thái, thời gian ngồi,
khoảng cách mắt–màn hình, kết nối). Không hiện camera mặc định; nút 'Xem camera' mở cửa sổ riêng."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QBoxLayout, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton, QStackedWidget,
                               QScrollArea, QVBoxLayout, QWidget)

from posture_guidance import POSTURE_GUIDANCE, neck_reminder
from ui import icons
from ui.calibration_view import CalibrationView
from ui.login_view import LoginView
from ui.posture_illustration import PostureIllustration
from ui.tokens import color
from ui.widgets import Banner, ConnectionDot, StateBadge, tabular


BAD_STATES = {"BAD", "CANH BAO"}


def posture_issues(state):
    issues = []
    bad_neck = state.get("neck") in BAD_STATES
    posture_class = state.get("postureClass")
    if posture_class in POSTURE_GUIDANCE:
        issues.append((posture_class, *POSTURE_GUIDANCE[posture_class]))
    elif bad_neck:
        issues.append((None, "Chưa xác định được kiểu sai", "Ngồi thẳng và giữ tai, vai, hông trong khung."))
    if not state.get("frontSkipped"):
        if state.get("tilt") in BAD_STATES:
            title = "Nhô vai" if state.get("shoulderRaised") else "Lệch vai"
            issues.append(("SHOULDER", title, "Thả lỏng và đưa hai vai về ngang nhau."))
        if state.get("distance") in BAD_STATES:
            issues.append(("TOO_CLOSE", "Đang ngồi quá gần màn hình", "Lùi ghế ra xa màn hình."))
    return issues or [(None, "Chưa xác định được kiểu sai", "Ngồi thẳng và giữ tai, vai, hông trong khung.")]


def fmt_duration(sec):
    sec = int(max(sec, 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class MainWindow(QMainWindow):
    cameraRequested = Signal()
    loginClicked = Signal()                      # link "Đăng nhập" ở chế độ không đăng nhập
    logoutRequested = Signal()
    recalibrateRequested = Signal()
    distanceRulerRequested = Signal()
    skipFrontRequested = Signal()
    setupRequested = Signal()
    settingsRequested = Signal()
    retryCameraRequested = Signal()
    streamRequested = Signal(object)
    progressRequested = Signal()
    telemetryRequested = Signal()
    workspaceRequested = Signal()

    PAGE_LOGIN, PAGE_STATUS = 0, 1

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Posture Monitor")
        self.setMinimumSize(400, 400)
        self.resize(860, 660)
        root = QWidget()
        root.setObjectName("root")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(root)
        self.setCentralWidget(scroll)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.setSpacing(16)
        header = QHBoxLayout()
        brand = QLabel("Giám sát tư thế")
        brand.setObjectName("pageTitle")
        header.addWidget(brand, 1)
        self.btn_settings = QPushButton("Cài đặt")
        self.btn_settings.setIcon(icons.icon("settings", color("foreground"), 16))
        self.btn_settings.setMinimumHeight(44)
        self.btn_settings.clicked.connect(self.settingsRequested)
        header.addWidget(self.btn_settings)
        outer.addLayout(header)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)
        self.btn_distance_ruler = QPushButton("Hiệu chỉnh khoảng cách mắt–camera")
        self.btn_distance_ruler.setMinimumHeight(44)
        self.btn_distance_ruler.clicked.connect(self.distanceRulerRequested)
        outer.addWidget(self.btn_distance_ruler)
        self.btn_setup = QPushButton("Thiết lập lại camera")
        self.btn_setup.setMinimumHeight(44)
        self.btn_setup.clicked.connect(self.setupRequested)
        outer.addWidget(self.btn_setup, 0, Qt.AlignLeft)

        self.login = LoginView()
        self.stack.addWidget(self.login)
        self.stack.addWidget(self._build_status_page())
        self._arrange_monitor()
        self.show_login()
        self.set_state(dict(state="OFFLINE"))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "monitor_layout"):
            self._arrange_monitor()

    def _arrange_monitor(self):
        direction = QBoxLayout.LeftToRight if self.width() >= 800 else QBoxLayout.TopToBottom
        self.monitor_layout.setDirection(direction)

    def _build_status_page(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)

        self.banner = Banner()

        panel = QFrame()
        panel.setObjectName("panel")
        outer_pl = QVBoxLayout(panel)
        outer_pl.setContentsMargins(24, 20, 24, 20)
        self.panel_stack = QStackedWidget()
        outer_pl.addWidget(self.panel_stack)
        self.calib_view = CalibrationView()
        self.calib_view.recalibrateRequested.connect(self.recalibrateRequested)
        self.calib_view.skipFrontRequested.connect(self.skipFrontRequested)
        run_page = QWidget()
        self.monitor_layout = QBoxLayout(QBoxLayout.LeftToRight, run_page)
        self.monitor_layout.setContentsMargins(0, 0, 0, 0)
        self.monitor_layout.setSpacing(16)
        readings = QWidget()
        self.monitor_layout.addWidget(readings, 1)
        pl = QVBoxLayout(readings)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(8)
        self.badge = StateBadge()
        pl.addWidget(self.badge, 0, Qt.AlignLeft)
        self.primary_alert = Banner()
        self.primary_alert.title.setObjectName("sectionTitle")
        self.primary_alert.title.setWordWrap(True)
        pl.addWidget(self.primary_alert)
        self.primary_group = None
        self.primary_content = None
        self.hint = QLabel("")
        self.hint.setTextFormat(Qt.PlainText)
        self.hint.setAccessibleName("Điều cần chỉnh")
        self.hint.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.hint.setWordWrap(True)
        pl.addWidget(self.hint)
        self.illustration = PostureIllustration()
        self.monitor_layout.addWidget(self.illustration, 1, Qt.AlignTop)
        self.btn_retry = QPushButton("Thử lại camera")
        self.btn_retry.setMinimumHeight(44)
        self.btn_retry.clicked.connect(self.retryCameraRequested)
        pl.addWidget(self.btn_retry)
        self.btn_recal = QPushButton("Hiệu chỉnh lại")
        self.btn_recal.setObjectName("link")
        self.btn_recal.setToolTip("Ngồi thẳng và đo lại tư thế chuẩn")
        self.btn_recal.clicked.connect(self.recalibrateRequested)

        stats = QHBoxLayout()
        stats.setSpacing(8)
        cap1, cap2 = QLabel("Thời gian ngồi"), QLabel("Khoảng cách mắt–camera")
        for c in (cap1, cap2):
            c.setObjectName("note")
            c.setWordWrap(True)
        self.sit = QLabel("00:00")
        self.sit.setObjectName("pageTitle")
        self.sit.setFont(tabular(self.sit.font()))
        self.dist = QLabel("Chưa đo")
        self.dist.setObjectName("pageTitle")
        self.dist.setFont(tabular(self.dist.font()))
        for caption, value in ((cap1, self.sit), (cap2, self.dist)):
            tile = QFrame()
            tile.setObjectName("readingTile")
            column = QVBoxLayout(tile)
            column.setContentsMargins(12, 10, 12, 10)
            column.addWidget(caption)
            column.addWidget(value)
            stats.addWidget(tile, 1)
        pl.addLayout(stats)
        self.front_note = QLabel()
        self.front_note.setObjectName("note")
        self.front_note.setWordWrap(True)
        pl.addWidget(self.front_note)
        self.btn_cam = QPushButton("Xem camera")
        self.btn_cam.setIcon(icons.icon("video", color("foreground"), 16))
        self.btn_cam.setCursor(Qt.PointingHandCursor)
        self.btn_cam.clicked.connect(self.cameraRequested)
        camera_actions = QHBoxLayout()
        camera_actions.addWidget(self.btn_cam)
        camera_actions.addWidget(self.btn_recal)
        camera_actions.addStretch()
        pl.addLayout(camera_actions)
        pl.addStretch(1)
        self.panel_stack.addWidget(run_page)           # 0: đang theo dõi
        self.panel_stack.addWidget(self.calib_view)    # 1: hiệu chỉnh
        outer.addWidget(panel, 1)
        outer.addWidget(self.banner)

        bottom = QHBoxLayout()
        left = QVBoxLayout()
        left.setSpacing(2)
        self.conn = ConnectionDot()
        self.conn.text.setWordWrap(True)
        left.addWidget(self.conn)
        self.account = QLabel("")
        self.account.setTextFormat(Qt.PlainText)
        self.account.setObjectName("note")
        self.account.setWordWrap(True)
        self.account.setIndent(20)
        self.btn_logout = QPushButton("Đăng xuất")
        self.btn_logout.setMinimumHeight(44)
        self.btn_logout.clicked.connect(self.logoutRequested)
        account_row = QHBoxLayout()
        account_row.addWidget(self.account, 1)
        account_row.addWidget(self.btn_logout)
        left.addLayout(account_row)
        self.config_status = QLabel()
        self.config_status.setTextFormat(Qt.PlainText)
        self.config_status.setObjectName('note')
        self.config_status.setWordWrap(True)
        left.addWidget(self.config_status)
        self.btn_login = QPushButton("Đăng nhập")
        self.btn_login.setObjectName("link")
        self.btn_login.setToolTip("Đăng nhập để gửi dữ liệu lên máy chủ và xem trên web")
        self.btn_login.clicked.connect(self.loginClicked)
        left.addWidget(self.btn_login, 0, Qt.AlignLeft)
        bottom.addLayout(left, 1)
        tools = QPushButton("Công cụ")
        tools.setCheckable(True)
        tools.setObjectName("link")
        tools.setMinimumHeight(44)
        bottom.addWidget(tools, 0, Qt.AlignTop)
        outer.addLayout(bottom)
        tool_panel = QWidget()
        tool_panel.hide()
        tools.toggled.connect(tool_panel.setVisible)
        tool_layout = QVBoxLayout(tool_panel)
        tool_layout.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(tool_panel)
        self.btn_progress = QPushButton('Nghỉ và phản hồi')
        self.btn_progress.setMinimumHeight(44)
        self.btn_progress.clicked.connect(self.progressRequested)
        tool_layout.addWidget(self.btn_progress)
        self.btn_telemetry = QPushButton('Dữ liệu trên máy')
        self.btn_telemetry.setMinimumHeight(44)
        self.btn_telemetry.clicked.connect(self.telemetryRequested)
        tool_layout.addWidget(self.btn_telemetry)
        self.btn_workspace = QPushButton('Vị trí làm việc')
        self.btn_workspace.setMinimumHeight(44)
        self.btn_workspace.clicked.connect(self.workspaceRequested)
        tool_layout.addWidget(self.btn_workspace)
        self.share = QFrame(self)
        self.share.hide()
        self.share.setObjectName("panel")
        sl = QVBoxLayout(self.share)
        sl.setContentsMargins(16, 16, 16, 16)
        label = QLabel("Chia sẻ camera lên web")
        label.setObjectName("sectionTitle")
        sl.addWidget(label)
        choice = QHBoxLayout()
        self.stream_camera = QComboBox()
        self.stream_camera.addItem("Camera hông", "side")
        self.stream_camera.addItem("Camera trước", "front")
        self.stream_camera.addItem("Cả hai camera", "both")
        self.stream_camera.setAccessibleName("Camera chia sẻ lên web")
        self.stream_camera.setMinimumHeight(44)
        choice.addWidget(self.stream_camera, 1)
        self.btn_stream = QPushButton("Bật chia sẻ")
        self.btn_stream.setMinimumHeight(44)
        self.btn_stream.clicked.connect(lambda: self.streamRequested.emit(None if self._sharing else self.stream_camera.currentData()))
        choice.addWidget(self.btn_stream)
        sl.addLayout(choice)
        self._sharing = False
        self.stream_org = QCheckBox("Chia sẻ với quản trị viên tổ chức")
        self.stream_org.setMinimumHeight(44)
        sl.addWidget(self.stream_org)
        self.stream_note = QLabel()
        self.stream_note.setObjectName("note")
        self.stream_note.setWordWrap(True)
        sl.addWidget(self.stream_note)
        self.stream_device = QLabel()
        self.stream_device.setObjectName('note')
        self.stream_device.setTextFormat(Qt.PlainText)
        self.stream_device.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.stream_device.setWordWrap(True)
        self.stream_device.setAccessibleName('Mã thiết bị để xem camera trên web')
        sl.addWidget(self.stream_device)
        privacy = QLabel("Chỉ tài khoản của bạn xem được. Không ghi hình.\nĐóng cửa sổ vẫn chia sẻ; bấm Dừng chia sẻ để dừng.")
        privacy.setObjectName("note")
        privacy.setWordWrap(True)
        sl.addWidget(privacy)
        self.set_stream({}, False)
        self.set_account(None)
        return page

    def set_stream(self, info, available):
        self.stream_device.setText('Mã thiết bị trên web: ' + info['deviceId'] if available and info.get('deviceId') else '')
        states = info.get("states", {})
        was_sharing = self._sharing
        self._sharing = bool(states)
        org_available = available and bool(info.get("organizationAvailable"))
        self.stream_org.setVisible(org_available)
        self.stream_org.setEnabled(org_available and not self._sharing)
        if self._sharing:
            self.stream_org.setChecked(bool(info.get("organizationSharing")))
        elif not org_available or was_sharing:
            self.stream_org.setChecked(False)
        self.btn_stream.setText("Dừng chia sẻ" if self._sharing else "Bật chia sẻ")
        self.btn_stream.setEnabled(available)
        self.stream_camera.setEnabled(available and not self._sharing)
        front_available = bool(info.get("frontAvailable"))
        for index in (1, 2):
            self.stream_camera.model().item(index).setEnabled(front_available)
        if self._sharing:
            camera = "both" if len(states) == 2 else next(iter(states))
            self.stream_camera.setCurrentIndex(self.stream_camera.findData(camera))
        elif not front_available:
            self.stream_camera.setCurrentIndex(0)
        labels = {"side": "Camera hông", "front": "Camera trước"}
        messages = {
            "connecting": "Đang kết nối…",
            "publishing": "Đang chia sẻ",
            "retrying": "Đang thử lại",
        }
        notes = [f"{labels[angle]}: {messages.get(state, 'Đã dừng')}" for angle, state in states.items()]
        if info.get("error"):
            notes.append(info["error"])
        self.stream_note.setText("\n".join(notes) if notes else (
            "Chưa chia sẻ camera." if available else "Đăng nhập và mở camera để chia sẻ lên web."))

    def closeEvent(self, e):
        """Đóng cửa sổ = thu xuống khay; chỉ thoát bằng menu khay."""
        e.ignore()
        self.hide()

    # ---------------------------------------------------------------- chuyển trang
    def show_login(self):
        self.stack.setCurrentIndex(self.PAGE_LOGIN)
        self.btn_distance_ruler.hide()

    def show_status(self):
        self.stack.setCurrentIndex(self.PAGE_STATUS)

    def on_login_page(self):
        return self.stack.currentIndex() == self.PAGE_LOGIN

    def set_account(self, account):
        """None là chế độ không đăng nhập."""
        self.account.setVisible(account is not None)
        self.account.setText("" if account is None else account or "Đã đăng nhập")
        self.btn_logout.setVisible(account is not None)
        self.btn_login.setVisible(account is None)

    def set_logout_pending(self, pending):
        self.btn_logout.setEnabled(not pending)
        self.btn_logout.setText("Đang đăng xuất…" if pending else "Đăng xuất")

    # ---------------------------------------------------------------- cập nhật từ engine
    def set_state(self, s):
        st = s.get("state", "OFFLINE")
        issues = posture_issues(s) if st == "BAD" else ()
        self.illustration.set_issues(st, issues)
        self.badge.set_state(st)
        calibrating = st == "CALIBRATING"
        self.btn_retry.setVisible(st == "CAMERA_LOST" or bool(s.get("cameraRetry")))
        self.panel_stack.setCurrentIndex(1 if calibrating else 0)
        if calibrating:
            self.calib_view.update_view(s.get("calib"), s.get("calibLeft", 0), self._calib_seconds(s))
        skipped = bool(s.get("frontSkipped"))
        front_available = not skipped and bool((s.get("stream") or {}).get("frontAvailable"))
        self.btn_distance_ruler.setVisible(front_available and not self.on_login_page())
        if skipped:
            self.front_note.setText("Camera trước đã bỏ qua. Chưa đo lệch vai và khoảng cách.")
        elif (s.get("stream") or {}).get("frontAvailable"):
            self.front_note.setText("Camera trước đang dùng để đo vai và khoảng cách.")
        else:
            self.front_note.clear()
        self.front_note.setVisible(bool(self.front_note.text()))
        if st != "BAD":
            self.primary_group = None
            self.primary_alert.hide()
        if st == "AWAY":
            self.hint.setText("Không thấy bạn trước camera.")
        elif st == "OFFLINE":
            self.hint.setText("Camera chưa hoạt động.")
        elif st == 'UNKNOWN':
            self.hint.setText('Đang chờ đủ mẫu hợp lệ. Giữ người trong khung camera và kiểm tra góc nhìn.')
        elif st == 'CAMERA_LOST':
            self.hint.setText('Kiểm tra camera rồi chọn Thử lại camera hoặc Thiết lập lại camera.')
        elif st == "BAD":
            self._show_issues(s, issues)
        else:
            self.hint.clear()
        self.btn_recal.setVisible(st in ("GOOD", "BAD", "AWAY", "UNKNOWN"))
        self.sit.setText(fmt_duration(s.get("sittingSec", 0)) if st not in ("OFFLINE",) else "00:00")
        d = s.get("distanceCm")
        if d is None or st in ("OFFLINE", "CALIBRATING"):
            self.dist.setText("Chưa đo")
        else:
            shown = f"{d:.1f}".removesuffix(".0").replace(".", ",")
            self.dist.setText(f"{shown} cm")

    @staticmethod
    def _calib_seconds(s):
        return (s.get("calib") or {}).get("seconds") or s.get("calibLeft") or 10

    def set_sync(self, info):
        self.conn.set_info(info)
        from config_sync import config_status_text
        self.config_status.setText(config_status_text(info.get('configStatus')) if info and info.get('hasServer') else '')
        if info and info.get('notificationStatus'):
            self.config_status.setText(self.config_status.text() + '\n' + info['notificationStatus'])
        if info and info.get('workspaceStatus'):
            self.config_status.setText(self.config_status.text() + '\n' + info['workspaceStatus'])
        self.config_status.setVisible(bool(self.config_status.text()))

    def _show_issues(self, state, issues):
        numbers = state.get("reminderNumbers", {})
        rows = []
        for code, title, tip in issues:
            group = {"SHOULDER": "SHOULDER_TILT", "TOO_CLOSE": "TOO_CLOSE"}.get(code, "NECK_TRUNK")
            number = numbers.get(group, 0)
            if group == "NECK_TRUNK" and number:
                title, tip = neck_reminder(code, state.get("consistentClass"), number)
            if number > 1:
                title += f" · Nhắc lần {number}"
            rows.append((group, number, title, tip))
        primary = max(rows, key=lambda row: (row[1], row[0] == self.primary_group))
        remaining = rows
        if primary[1]:
            group, _, title, tip = primary
            self.primary_group = group
            content = group, title, tip
            if self.primary_content != content or self.primary_alert.isHidden():
                self.primary_alert.show_alert(*content, persistent=True)
                self.primary_content = content
            remaining = [row for row in rows if row != primary]
        else:
            self.primary_group = None
            self.primary_alert.hide()
        self.hint.setText("\n\n".join(f"{title}\n{tip}" for _, _, title, tip in remaining))

    def show_notice(self, alert_type, title, body):
        if alert_type in ("NECK_TRUNK", "SHOULDER_TILT", "TOO_CLOSE"):
            return
        self.banner.show_alert(alert_type, title, body)
