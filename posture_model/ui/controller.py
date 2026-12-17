"""AppController: nối engine (QThread) với cửa sổ chính, khay hệ thống, thông báo, cửa sổ camera và phiên đăng nhập.

Vòng đời:  màn đăng nhập --đăng nhập / mở lại phiên đã nhớ--> chạy engine (có gửi, có config sync)
                         --"Dùng không đăng nhập"-----------> chạy engine chế độ local (chỉ nhắc, không gửi)
           đăng xuất (menu khay) / phiên hết hạn ------------> dừng engine, về màn đăng nhập (outbox vẫn giữ)
"""
import dataclasses
import os
import shutil
import sqlite3
import threading
import time
import json
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

from PySide6.QtCore import QObject, Qt, QTimer, Slot
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSystemTrayIcon, QVBoxLayout

import iot_config
import login_service
from api_session import AuthError
from alerts import machine_device_id
from distance_ruler import RulerProfiles
from engine import APP_DIR, EngineOptions, PostureEngine, load_config
from health_tips import HealthTips
from iot_notifier import IotNotifier
from ui import icons
from ui.app_icon import app_icon
from ui.bridge import EngineBridge, EngineThread, QtNotifier, Task
from ui.camera_view import CameraView
from ui.main_window import MainWindow
from ui.survey_card import SurveyCard
from ui.theme import apply_theme
from ui.tokens import alert_info, color, status_color
from ui.tray import TrayController


class AlertDialog(QDialog):
    """Hộp thoại mức Cao. Hiện không giành bàn phím (không kích hoạt cửa sổ), luôn nằm trên cùng."""

    def __init__(self, alert_type, title, body, parent=None):
        super().__init__(parent, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.setObjectName("alertDialog")
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setWindowTitle(title)
        info = alert_info(alert_type)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 20)
        lay.setSpacing(12)
        head = QHBoxLayout()
        ic = QLabel()
        col = color("primary") if info["group"] == "rest" else status_color("BAD")
        ic.setPixmap(icons.pixmap(info["icon"], col, 24))
        t = QLabel(title)
        t.setObjectName("sectionTitle")
        head.addWidget(ic)
        head.addWidget(t, 1)
        lay.addLayout(head)
        msg = QLabel(body)
        msg.setWordWrap(True)
        msg.setMinimumWidth(320)
        lay.addWidget(msg)
        btn = QPushButton("Đã ngồi lại")
        btn.setObjectName("primary")
        btn.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(btn)
        lay.addLayout(row)


def beep(sev):
    try:
        import winsound
        for _ in range(2 if sev == "HIGH" else 1):
            winsound.Beep(1000, 250)
            time.sleep(0.1)
    except Exception:
        pass


def make_store():
    """CredentialStore (Windows Credential Manager); None nếu keyring không dùng được (app vẫn chạy, chỉ không nhớ phiên)."""
    try:
        from credentials import CredentialStore
        return CredentialStore()
    except Exception as e:
        print("Không dùng được kho khóa của hệ điều hành, sẽ không ghi nhớ đăng nhập:", e)
        return None


class AppController(QObject):
    def __init__(self, app: QApplication, opts: EngineOptions, store="auto", base_url=None, auto_resume=True,
                 cli_cameras=False):
        super().__init__()
        self.app, self.opts, self.auto_resume = app, opts, auto_resume
        # --side/--front gõ trên dòng lệnh: thắng hồ sơ camera đã lưu theo tài khoản (xem _start_session).
        self.cli_cameras = cli_cameras
        apply_theme(app)
        app.setQuitOnLastWindowClosed(False)
        self.cfg, self.model_cfg = load_config(opts.config)
        if base_url is not None:                       # --api-base-url: ưu tiên hơn app_config.json (chỉ trong RAM)
            self.cfg.values["api_base_url"] = base_url
        self.store = make_store() if store == "auto" else store
        self.default_outbox = os.path.join(APP_DIR, "out", "outbox.db")

        self.mode = "login"                            # login | session | local
        self.auth = None
        self.remember = False
        self.engine = self.thread = None
        self._leaving = False
        self._tasks = {}
        self._dialog = None
        self._settings_dialog = None
        self._distance_dialog = None
        self._ruler_retry_cm = None
        self._engine_error = None
        self._last_state_received = None
        self._state_stale = False
        self._commands = None
        self._command_busy = False
        self._command_stop = threading.Event()
        self._progress_dialog = None
        self._telemetry_dialog = None
        self._telemetry_path = None
        self._workspace_dialog = None
        self._workspace_selection = dict(workspaceId=None, name='Chưa gán vị trí')

        self.window = MainWindow()
        self.tray = TrayController()
        self.camera = CameraView()
        self.bridge = EngineBridge()
        self.notifier = QtNotifier(self.cfg)
        self.notifier.tips = HealthTips(os.path.join(APP_DIR, 'out', 'health_kb_cache.json'))   # cache offline; đồng bộ khi đăng nhập
        self.iot = IotNotifier(iot_config.load(), app_cfg=self.cfg)    # luôn tạo để bật/tắt trong thiết lập có hiệu lực ngay
        self.window.setWindowIcon(app_icon())

        b = self.bridge
        b.state.connect(self._on_state)
        b.ruler.connect(self._on_ruler)
        b.sync.connect(self._on_sync)
        b.frame.connect(self._on_frame)
        b.finished.connect(self._on_finished)
        b.error.connect(self._on_error)
        b.alert.connect(self._remember_progress_episode)
        self.survey_card = SurveyCard(self.window)
        b.survey.connect(self._show_survey)
        b.survey_hide.connect(self.survey_card.dismiss)
        self.survey_card.answered.connect(self._answer_survey)
        self.window.progressRequested.connect(self.show_progress)
        self.window.telemetryRequested.connect(self.show_telemetry)
        self.window.workspaceRequested.connect(self.show_workspace)
        self._command_timer = QTimer(self)
        self._command_timer.setInterval(15000)
        self._command_timer.timeout.connect(self._sync_commands)
        self._command_timer.start()
        self._state_timer = QTimer(self)
        self._state_timer.setInterval(1000)
        self._state_timer.timeout.connect(self._check_state_freshness)
        self._state_timer.start()
        self.notifier.notice.connect(self._on_notice)
        self.window.cameraRequested.connect(self.open_camera)
        self.window.loginClicked.connect(self.go_login)
        self.window.logoutRequested.connect(self.confirm_logout)
        self.window.recalibrateRequested.connect(self.request_recalibrate)
        self.window.distanceRulerRequested.connect(self.open_distance_setup)
        self.window.skipFrontRequested.connect(self.request_skip_front)
        self.window.setupRequested.connect(self.configure_devices)
        self.window.settingsRequested.connect(self.open_settings)
        self.window.retryCameraRequested.connect(self.retry_camera)
        self.window.streamRequested.connect(self.request_stream)
        self.window.login.loginRequested.connect(self._on_login_submit)
        self.window.login.localRequested.connect(self._on_local)
        self.camera.closed.connect(self._camera_closed)
        self.tray.openRequested.connect(self.show_window)
        self.tray.recalibrateRequested.connect(self.request_recalibrate)
        self.tray.logoutRequested.connect(self.logout)
        self.tray.loginRequested.connect(self.go_login)
        self.tray.quitRequested.connect(self.quit)
        self.app.aboutToQuit.connect(self._shutdown)

    @property
    def base_url(self):
        return self.cfg["api_base_url"]

    # ---------------------------------------------------------------- khởi động / thoát
    def start(self, local_by_default=False):
        self.tray.show()
        self.window.show()
        self._to_login()
        saved = self.store.load() if self.store else None
        if saved:
            self.window.login.prefill(saved["email"])
            if self.auto_resume and self.base_url:
                self._begin_resume()
                return
        if local_by_default:
            self._on_local()

    def show_window(self):
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def configure_devices(self):
        # Đợi engine trả camera trước khi xem ảnh kiểm tra; giữ phiên và outbox hiện có.
        if self._leaving or any(t.isRunning() for t in self._tasks):
            return
        mode = self.mode
        camera_opts = getattr(self.engine, 'o', self.opts)
        auth = self.auth
        workspace_id = self._workspace_selection['workspaceId']
        self._leaving = True
        self.window.btn_setup.setEnabled(False)

        def configure():
            from ui.camera_setup import CameraSetupDialog
            self.camera.hide()
            dialog = CameraSetupDialog(camera_opts.side, camera_opts.front, self.window)
            if dialog.exec() == CameraSetupDialog.Accepted:
                side, front = dialog.result_values
                self.opts = dataclasses.replace(self.opts, side=side, front=front,
                                                side_video=None, front_video=None,
                                                distance_choice=dialog.distance_choice)
                if mode == 'session' and auth is not None and self.auth is auth:
                    from alerts import machine_device_id
                    try:
                        profiles = self._workspace_profiles()
                        profiles.save_cameras(auth, machine_device_id(), workspace_id, side, front, self.cfg.profile)
                        if workspace_id:
                            from workspace_setup import WorkspaceSetup
                            setup = WorkspaceSetup(profiles.path)
                            cameras = profiles.cameras(auth, machine_device_id(), workspace_id)
                            context = setup.select(auth, machine_device_id(), workspace_id, cameras)
                            if dialog.checked_cameras and dialog.checked_cameras[:2] == (side, front):
                                setup.confirm(context, 'CAMERA', dialog.checked_cameras[2])
                    except (OSError, ValueError, sqlite3.Error):
                        self.window.hint.setText('Chưa lưu được lựa chọn camera theo vị trí. Kiểm tra quyền ghi trước khi thiết lập lại.')
            dialog.deleteLater()
            self._leaving = False
            self.window.btn_setup.setEnabled(True)
            if mode == "session":
                self._start_session(self.auth, self.remember)
            elif mode == "local":
                self._on_local()
            else:
                self.window.login.set_server(self.base_url)
        self._stop_engine(configure)

    def open_settings(self):
        if self._leaving or self._settings_dialog is not None or any(t.isRunning() for t in self._tasks):
            return
        from ui.setup_view import SettingsDialog
        store = self._open_research_store() if self.mode == "session" else None
        auth = self.auth
        share = self.window.share
        dialog = SettingsDialog(self.base_url, self.window, server_editable=self.mode != "session",
                                iot=self.iot, research_store=store, share=share)
        self._settings_dialog = dialog
        try:
            if dialog.exec() == SettingsDialog.Accepted and auth is self.auth:
                self.cfg.values["api_base_url"] = dialog.server_value
                self.window.login.set_server(self.base_url)
                if self.mode == "session" and dialog.research_changed:
                    self._stop_engine(lambda: self._start_session(auth, self.remember))
        finally:
            share.hide()
            share.setParent(self.window)
            dialog.deleteLater()
            self._settings_dialog = None
            if store is not None:
                store.close()

    def retry_camera(self):
        if self._leaving or self.mode == "login":
            return
        mode = self.mode
        self._stop_engine(lambda: self._start_session(self.auth, self.remember) if mode == "session" else self._on_local())

    def quit(self):
        modal = self.app.activeModalWidget()
        if modal is None or modal.close():
            self.app.quit()

    def _shutdown(self):
        self._leaving = True
        self._command_timer.stop()
        self._state_timer.stop()
        self._command_stop.set()
        self._clear_notices()
        self.camera.hide()
        if self.engine is not None:
            self.engine.want_frames = False
            self.engine.stop()
        if self.thread is not None and not self.thread.wait(20000):
            self.thread.terminate()
        if self.auth is not None and not self.remember:     # không nhớ đăng nhập: thu hồi phiên khi thoát
            login_service.logout(self.auth, self.store)
        self.tray.hide()
        for task in list(self._tasks):
            task.wait(30000)

    def _track(self, task, on_done, on_failed):
        """Chạy task nền; kết quả trả về luồng giao diện qua slot của QObject (lambda nối trực tiếp sẽ chạy ở luồng nền)."""
        self._tasks[task] = (on_done, on_failed)
        task.done.connect(self._task_done)
        task.failed.connect(self._task_failed)
        task.finished.connect(self._task_finished)
        task.start()

    @Slot(object)
    def _task_done(self, result):
        cb = self._tasks.get(self.sender())
        if cb:
            cb[0](result)

    @Slot(object)
    def _task_failed(self, error):
        cb = self._tasks.get(self.sender())
        if cb:
            cb[1](error)

    @Slot()
    def _task_finished(self):
        t = self.sender()
        if t in self._tasks and t.isFinished():
            QTimer.singleShot(0, lambda: self._tasks.pop(t, None))

    # ---------------------------------------------------------------- đăng nhập
    def _to_login(self, error=None, info=None):
        """Về màn đăng nhập. Engine đã dừng. Outbox vẫn giữ trên đĩa."""
        self._clear_notices()
        if self._settings_dialog is not None:
            self._settings_dialog.invalidate()
        if self._distance_dialog is not None:
            self._distance_dialog.reject()
        self._command_stop.set()
        if self._progress_dialog is not None:
            self._progress_dialog.close()
        if self._telemetry_dialog is not None:
            self._telemetry_dialog.close()
        if self._workspace_dialog is not None:
            self._workspace_dialog.close()
        self._telemetry_path = None
        self._workspace_selection = dict(workspaceId=None, name='Chưa gán vị trí')
        self.cfg.apply_profile({})
        self.auth, self.remember, self.mode = None, False, "login"
        self.engine = self.thread = None
        self._leaving = False
        self._engine_error = None
        self.cfg.remote = {}                           # bỏ cấu hình máy chủ của tài khoản cũ
        self.window.show_login()
        self.window.set_account(None)
        self.window.set_logout_pending(False)
        self.window.set_state(dict(state="OFFLINE"))
        self.window.set_sync(None)
        self.window.set_stream({}, False)
        self.tray.set_state("OFFLINE")
        self.tray.set_mode("login")
        lg = self.window.login
        lg.set_server(self.base_url)
        lg.reset()
        lg.show_error(error or "")
        if info:
            lg.show_info(info)

    def go_login(self):
        """Từ chế độ không đăng nhập quay về màn đăng nhập."""
        self._stop_engine(lambda: (self._to_login(), self.show_window()))

    def _begin_resume(self):
        self.window.login.set_busy(True, "Đang mở lại phiên…")
        self._track(Task(lambda: login_service.resume(self.base_url, self.store)),
                    self._on_resumed, lambda e: self._on_resumed((None, f"Lỗi không mong đợi: {e}", False)))

    def _on_resumed(self, result):
        auth, message, _cleared = result
        lg = self.window.login
        lg.set_busy(False)
        if auth is not None:
            self._start_session(auth, remember=True)
        elif message:
            lg.show_error(message)

    def _on_login_submit(self, email, password, remember, code):
        lg = self.window.login
        lg.set_busy(True)
        base = self.base_url
        self._track(Task(lambda: login_service.login(base, email, password, self.store, remember, code)),
                    lambda auth: self._on_logged_in(auth, remember),
                    lambda e: self._on_login_failed(e, base))

    def _on_logged_in(self, auth, remember):
        self.window.login.set_busy(False)
        self._start_session(auth, remember)

    def _on_login_failed(self, error, base):
        lg = self.window.login
        lg.set_busy(False)
        if isinstance(error, AuthError):
            lg.set_factor_required(error.kind in ("mfa_required", "mfa_invalid", "mfa_rate_limited"))
            lg.show_error(login_service.describe(error, base, "login"))
        else:
            lg.show_error(f"Có lỗi không mong đợi khi đăng nhập: {error}")

    # ---------------------------------------------------------------- chạy engine
    def _user_outbox(self, auth):
        """Separate server/owner scopes; preserve legacy IDs and require explicit source linkage."""
        from outbox import Outbox, scoped_path
        if self.opts.outbox != self.default_outbox:
            return self.opts.outbox
        directory = os.path.dirname(self.default_outbox)
        target = scoped_path(directory, auth.base_url, auth.user_id)
        legacy = os.path.join(directory, f'outbox-{auth.user_id}.db')
        if os.path.exists(legacy) and not os.path.exists(target):
            box = Outbox(legacy)
            try:
                try:
                    box.bind(auth.base_url, auth.user_id)
                    return legacy
                except ValueError:
                    context = box.db.execute('SELECT server,owner FROM outbox_context WHERE singleton=1').fetchone()
                    if context is None:
                        answer = QMessageBox.question(self.window, 'Dữ liệu từ phiên bản cũ',
                            'Có dữ liệu cũ chưa ghi máy chủ nguồn. Chỉ chọn Có nếu dữ liệu thuộc máy chủ đang đăng nhập:\n'
                            + auth.base_url + '\nGắn dữ liệu cũ với máy chủ này để tiếp tục gửi? Chọn Không sẽ giữ nguyên file cũ và tạo hộp dữ liệu riêng.',
                            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                        if answer == QMessageBox.Yes:
                            box.bind(auth.base_url, auth.user_id, allow_legacy=True)
                            return legacy
            except (ValueError, sqlite3.Error):
                QMessageBox.warning(self.window, 'Giữ dữ liệu cũ', 'Chưa xác nhận được chủ sở hữu dữ liệu cũ. File cũ được giữ nguyên; phiên này dùng hộp dữ liệu riêng.')
            finally:
                box.close()
        return target

    def _start_session(self, auth, remember):
        self.notifier.policy.reset()
        self.auth, self.remember = auth, remember
        self._command_stop = threading.Event()
        if self.notifier.tips is not None:                  # đồng bộ mẹo sức khỏe nền, không chặn khởi động; lỗi thì dùng cache
            threading.Thread(target=self.notifier.tips.refresh, args=(auth,), daemon=True, name="health-tips").start()
        config_sync = None
        try:
            from config_sync import ConfigSync       # bật config sync sau đăng nhập (như --sync-config)
            config_sync = ConfigSync(auth)
        except ImportError:
            print("Thiếu python-socketio: không đồng bộ cấu hình. Cài bằng pip install -r requirements.txt")
        opts = dataclasses.replace(self.opts, send=True, outbox=self._user_outbox(auth),
                                   research_db=self._research_db(auth))
        from alerts import machine_device_id
        from workspace_profiles import CAMERA_DEFAULTS
        self.cfg.apply_profile(CAMERA_DEFAULTS)
        try:
            profiles = self._workspace_profiles()
            selected = profiles.selection(auth, machine_device_id())
            cameras = profiles.cameras(auth, machine_device_id(), selected['workspaceId'])
            # 10/12/2026: hồ sơ cũ side=1/front=0 đè lệnh --side 0 --front 1, mỗi lần mở phiên (cả sau khi lưu thước)
            # camera hông lại thành webcam. Camera chọn trên dòng lệnh khác hồ sơ thì dùng lệnh và ghi lại hồ sơ.
            if cameras and self.cli_cameras and (str(cameras['side']), str(cameras['front'])) != (str(opts.side), str(opts.front)):
                cameras = None
            if cameras:
                self.cfg.apply_profile(cameras['settings'])
                opts = dataclasses.replace(opts, side=cameras['side'], front=cameras['front'])
            elif not opts.side_video and not opts.front_video:
                profiles.save_cameras(auth, machine_device_id(), selected['workspaceId'], opts.side, opts.front, CAMERA_DEFAULTS)
            self._workspace_selection = selected
            opts = dataclasses.replace(opts, workspace_id=selected['workspaceId'], workspace_name=selected['name'], workspace_db=profiles.path)
            if selected['workspaceId'] and not opts.side_video and not opts.front_video:
                from workspace_profiles import camera_value
                from workspace_setup import WorkspaceSetup
                setup = WorkspaceSetup(profiles.path)
                context = setup.select(auth, machine_device_id(), selected['workspaceId'],
                                       cameras or camera_value(opts.side, opts.front, CAMERA_DEFAULTS))
                opts = dataclasses.replace(opts, setup_context=context)
        except (OSError, ValueError, KeyError, sqlite3.Error):
            self._workspace_selection = dict(workspaceId=None, name='Chưa đọc được hồ sơ trên máy')
            self.window.hint.setText('Chưa đọc được hồ sơ camera. Phiên này dùng cấu hình mặc định và đo lại; kiểm tra quyền đọc/ghi trên máy.')
        self._telemetry_path = opts.outbox
        self._run_engine(opts, auth, config_sync, "session")
        self.window.set_account(auth.email or auth.name or "")
        self._sync_commands()

    def _research_db(self, auth):
        """CSDL nghiên cứu theo (máy chủ, tài khoản): đổi người dùng không mang cờ sang người khác."""
        from research import research_path
        return research_path(os.path.join(os.path.dirname(self.default_outbox), "research"), auth.base_url, auth.user_id)

    def _open_research_store(self):
        from research import ResearchStore
        if not self.auth:
            return None
        try:
            return ResearchStore(self._research_db(self.auth))
        except (OSError, sqlite3.Error):
            return None

    @Slot(str)
    def _show_survey(self, session_id):
        if self.mode == "session" and not self._leaving:
            self.survey_card.present()

    @Slot(str)
    def _answer_survey(self, value):
        if self.engine is not None:
            self.engine.answer_survey(value)

    def _on_local(self):
        """'Dùng không đăng nhập': chỉ nhắc tại chỗ, không ghi outbox, không gửi gì."""
        self.notifier.policy.reset()
        self.cfg.apply_profile({})
        self._run_engine(dataclasses.replace(self.opts, send=False), None, None, "local")
        self.window.set_account(None)

    def _run_engine(self, opts, auth, config_sync, mode):
        from ui.setup_view import media_rtsp_base, preferences
        owner = ("local", os.path.expanduser("~")) if auth is None else ("account", auth.base_url.rstrip("/"), str(auth.user_id),
                                                 opts.workspace_id or "")
        profiles = RulerProfiles(os.path.join(os.path.dirname(opts.outbox), "distance-calibration.db"),
                                 (*owner, machine_device_id()))
        choice = opts.distance_choice if opts.front == self.opts.front else None
        self.opts = dataclasses.replace(self.opts, distance_choice=None)
        opts = dataclasses.replace(opts, stream_rtsp_base=media_rtsp_base(preferences(), self.base_url, opts.stream_rtsp_base),
                                   distance_profiles=profiles, distance_choice=choice)
        self.mode = mode
        self._leaving = False
        self._engine_error = None
        self._last_state_received, self._state_stale = time.monotonic(), False
        self.engine = PostureEngine(opts, cfg=self.cfg, model_cfg=self.model_cfg, auth=auth, config_sync=config_sync,
                                    notifier=self.notifier, listener=self.bridge, iot=self.iot)
        self.engine.want_frames = True
        self.thread = EngineThread(self.engine)
        self.window.login.reset()
        self.window.show_status()
        self.window.set_state(dict(state="CALIBRATING", calibLeft=self.cfg["calib_sec"]))
        self.window.calib_view.preview.set_images([])
        self.window.set_stream({}, False)
        self.tray.set_mode(mode)
        self.thread.start()
        if self._ruler_retry_cm is not None:
            cm, self._ruler_retry_cm = self._ruler_retry_cm, None
            if self._distance_dialog is not None:
                self.engine.request_distance_ruler("start", cm)
        elif choice == "ruler":
            self.open_distance_setup()

    def _stop_engine(self, then):
        """Dừng engine không chặn giao diện; xong thì gọi then(). Không có engine thì gọi ngay."""
        self._clear_notices()
        th = self.thread
        if th is None or th.isFinished() or not th.isRunning():
            then()
            return
        self._leaving = True
        self.window.set_stream({}, False)
        self.engine.want_frames = False
        self.engine.stop()
        poll = QTimer(self)
        poll.setInterval(100)

        def check():
            if th.isFinished() or not th.isRunning():
                poll.stop()
                poll.deleteLater()
                then()
        poll.timeout.connect(check)
        poll.start()

    # ---------------------------------------------------------------- đăng xuất / hết phiên
    def confirm_logout(self):
        if self.mode != "session" or self._leaving:
            return
        auth = self.auth
        dialog = QMessageBox(self.window)
        dialog.setWindowTitle("Đăng xuất")
        dialog.setText("Đăng xuất khỏi tài khoản trên máy này?")
        dialog.setInformativeText("Phiên theo dõi sẽ dừng. Dữ liệu chưa gửi vẫn được giữ trên máy.")
        cancel = dialog.addButton("Hủy", QMessageBox.RejectRole)
        confirm = dialog.addButton("Đăng xuất", QMessageBox.AcceptRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        if dialog.clickedButton() == confirm and auth is self.auth:
            self.logout()
        dialog.deleteLater()

    def logout(self):
        """Dừng engine, thu hồi phiên, xóa thông tin đăng nhập và trở về màn đăng nhập."""
        if self.mode != "session" or self._leaving:
            return
        self._leaving = True
        auth = self.auth
        self.tray.act_logout.setEnabled(False)
        self.window.set_logout_pending(True)
        self.camera.hide()

        def after_stop():
            self._track(Task(lambda: login_service.logout(auth, self.store)),
                        lambda ok: self._after_logout(ok), lambda e: self._after_logout(False))
        self._stop_engine(after_stop)

    def _after_logout(self, server_revoked):
        self.tray.act_logout.setEnabled(True)
        note = "Đã đăng xuất. Dữ liệu chưa gửi vẫn được giữ trên máy."
        if not server_revoked:
            note += " (Không báo được cho máy chủ; phiên trên máy này đã xóa.)"
        self._to_login(info=note)
        self.show_window()

    def _session_lost(self, kind):
        """Không làm mới được phiên (401/hết hạn/bị thu hồi/mất kết nối lúc làm mới): về màn đăng nhập kèm lý do."""
        if kind in ("invalid", "inactive") and self.store:
            self.store.clear()
        msg = login_service.describe(AuthError("", kind or "invalid"), self.base_url, "runtime")
        self._stop_engine(lambda: (self._to_login(error=msg), self.show_window()))

    # ---------------------------------------------------------------- engine -> giao diện
    def _on_state(self, s):
        if self._leaving or self.mode == "login":
            return
        self._last_state_received, self._state_stale = time.monotonic(), False
        self.window.set_state(s)
        if self.engine is not None:
            self.engine.want_frames = s["state"] == "CALIBRATING" or self.camera.isVisible()
        self.window.set_stream(s.get("stream") or {}, self.mode == "session")
        self.tray.set_state(s["state"])

    def open_distance_setup(self):
        if self.engine is None or self._leaving or self._distance_dialog is not None:
            return
        opts = self.engine.o
        if (not opts.front_video and (opts.side_video or str(opts.front) == "-1")) or self.engine.front_skipped:
            return
        from ui.distance_setup import DistanceSetupDialog
        dialog = DistanceSetupDialog(self.window)
        self._distance_dialog = dialog
        dialog.requested.connect(self._ruler_action)
        dialog.finished.connect(self._ruler_closed)
        dialog.open()
        self.engine.request_distance_ruler("open")

    @Slot(str, object)
    def _ruler_action(self, action, cm):
        if self._distance_dialog is None or self.engine is None or self._leaving:
            return
        if self._engine_error or self._state_stale or not self.thread.isRunning():
            if action == "start":
                self._ruler_retry_cm = cm
                self.retry_camera()
            else:
                self._distance_dialog.update_view(dict(phase="failed", note="Camera đã dừng. Bấm Thử lại để kết nối."))
            return
        self.engine.request_distance_ruler(action, cm)

    @Slot(dict)
    def _on_ruler(self, status):
        if self._distance_dialog is not None and not self._leaving:
            self._distance_dialog.update_view(status)

    @Slot(int)
    def _ruler_closed(self, result):
        dialog, self._distance_dialog = self._distance_dialog, None
        self._ruler_retry_cm = None
        if dialog is not None:
            if result != QDialog.DialogCode.Accepted and self.engine is not None:
                self.engine.request_distance_ruler("cancel")
            dialog.deleteLater()

    def _check_state_freshness(self):
        if (self.mode == 'login' or self._leaving or self.engine is None or self._engine_error
                or self._last_state_received is None or self._state_stale):
            return
        if time.monotonic() - self._last_state_received > 3:
            self._state_stale = True
            self._clear_notices()
            self.window.set_state(dict(state="UNKNOWN", cameraRetry=True))
            self.window.hint.setText("Chưa nhận được hình mới. Kiểm tra camera rồi chọn Thử lại camera.")
            self.tray.set_state("UNKNOWN")
            if self._distance_dialog is not None:
                self._distance_dialog.update_view(dict(phase="failed", note="Chưa nhận được hình mới. Kiểm tra camera rồi bấm Thử lại."))

    def _on_sync(self, info):
        if self._leaving or self.mode == "login":
            return
        self.window.set_sync(info)
        if self.mode == "session" and info.get("authLost"):
            self._session_lost(info.get("lostKind"))

    def _on_finished(self, reason, stats):
        self._clear_notices()
        if self.mode != "login" and not self._leaving:
            self.window.set_state(dict(state='CAMERA_LOST' if self._engine_error or reason == 'camera_lost' else 'OFFLINE'))
            self.window.set_stream({}, False)
            self.tray.set_state("OFFLINE")
            if self._engine_error:
                self.window.hint.setText(self._engine_error)
            if self._distance_dialog is not None:
                note = self._engine_error or "Camera đã dừng. Kiểm tra kết nối rồi bấm Thử lại."
                self._distance_dialog.update_view(dict(phase="failed", note=note))
        if self.engine is not None:
            self.engine.want_frames = False

    def _on_error(self, msg):
        if self.mode == "login" or self._leaving:
            return
        self._engine_error = msg
        self.camera.hide()
        self._clear_notices()
        self.window.set_state(dict(state="CAMERA_LOST"))
        self.window.set_stream({}, False)
        self.window.hint.setText(self._engine_error)
        self.tray.set_state("OFFLINE")
        if self.tray.isVisible():
            self.tray.showMessage("Posture Monitor", msg, QSystemTrayIcon.Warning, 8000)

    def _clear_notices(self):
        self.window.primary_group = None
        self.window.primary_alert.hide()
        self.window.banner.hide()
        if self._dialog is not None:
            self._dialog.close()

    def _on_notice(self, title, body, sev, alert_type, event_type):
        """Kênh theo mức: LOW banner + toast; MEDIUM + bíp; HIGH + hộp thoại (tôn trọng notify_* trong cấu hình)."""
        if self._leaving or self.mode == "login" or self._engine_error:
            return
        if self.auth and alert_type in ('SIT_TOO_LONG', 'EYE_BREAK') and self._commands is not None:
            for record in self._commands.resources(self.auth, 'break/'):
                if record['deviceId'] == machine_device_id() and (record['state'] == 'IN_PROGRESS' or
                        record['state'] == 'SNOOZED' and record.get('snoozeUntil') and datetime.fromisoformat(record['snoozeUntil']) > datetime.now(timezone.utc)):
                    return
        self.window.show_notice(alert_type, title, body)
        channels = self.notifier.policy.decide()
        if self.cfg["notify_toast"] and channels['toast'] and self.tray.isVisible():
            self.tray.showMessage(title, body, QSystemTrayIcon.NoIcon, 6000)
        if sev in ("MEDIUM", "HIGH") and self.cfg["notify_sound"] and channels['sound'] and not self.iot.mutes_pc_beep:
            threading.Thread(target=beep, args=(sev,), daemon=True).start()
        if sev == "HIGH" and self.cfg["notify_popup"] and channels['popup'] and self._dialog is None:
            self._dialog = AlertDialog(alert_type, title, body)
            self._dialog.destroyed.connect(lambda *_: setattr(self, "_dialog", None))
            self._dialog.show()

    def _workspace_profiles(self):
        from workspace_profiles import WorkspaceProfiles
        return WorkspaceProfiles(os.path.join(os.path.dirname(self.default_outbox), 'workspace-profiles.db'))

    def show_workspace(self):
        if not self.auth or self.mode != 'session' or self._leaving:
            self.window.hint.setText('Đăng nhập để chọn hồ sơ vị trí của máy này.')
            return
        from ui.workspace_view import WorkspaceDialog
        from alerts import machine_device_id
        if self._workspace_dialog is not None:
            self._workspace_dialog.close()
        self._workspace_dialog = WorkspaceDialog(machine_device_id(), self._workspace_selection, self._apply_workspace, self._load_workspaces, self.window)
        self._workspace_dialog.show()
        self._load_workspaces()

    def _load_workspaces(self):
        auth, dialog = self.auth, self._workspace_dialog
        if auth is None or dialog is None or not dialog.isVisible() or self._leaving:
            return
        from workspace_profiles import choices
        from alerts import machine_device_id
        dialog.working(True, 'Đang lấy hồ sơ trên server…')
        def done(data):
            if self.auth is auth and dialog.isVisible() and not self._leaving:
                dialog.set_data(data)
        def failed(error):
            if self.auth is auth and dialog.isVisible():
                dialog.working(False, 'Chưa lấy được hồ sơ. Kiểm tra kết nối/backend đã cập nhật rồi tải lại; hồ sơ trên máy đang dùng vẫn giữ nguyên.')
        self._track(Task(lambda: choices(auth, machine_device_id())), done, failed)

    def _apply_workspace(self):
        auth, dialog = self.auth, self._workspace_dialog
        if auth is None or dialog is None or not dialog.isVisible() or self._leaving or not dialog.apply.isEnabled():
            return
        from workspace_profiles import request
        from alerts import machine_device_id
        key, body = dialog.payload()
        name = dialog.choice.currentText()
        dialog.working(True, 'Đang lưu hồ sơ; phiên camera hiện tại chưa thay đổi…')
        def done(result):
            if self.auth is not auth or not dialog.isVisible() or self._leaving:
                return
            if (not isinstance(result, dict) or result.get('deviceId') != machine_device_id()
                    or result.get('workspaceId') != body['workspaceId'] or result.get('deviceKey') != key
                    or result.get('version') != body['expectedVersion'] + 1 or result.get('status') != 'ACTIVE'):
                failed(ValueError('Workspace receipt mismatch'))
                return
            dialog.close()
            def restart():
                if self.auth is not auth:
                    return
                try:
                    self._workspace_profiles().select(auth, machine_device_id(), body['workspaceId'], name)
                except (OSError, ValueError, sqlite3.Error):
                    self.window.hint.setText('Server đã lưu nhưng chưa ghi được hồ sơ trên máy. Giữ hồ sơ cũ; kiểm tra quyền ghi rồi chọn lại.')
                self._leaving = False
                self._start_session(auth, self.remember)
            self._stop_engine(restart)
        def failed(error):
            if self.auth is auth and dialog.isVisible():
                dialog.working(False, 'Chưa xác nhận lưu được. Phiên camera vẫn giữ; thử lại cùng lựa chọn hoặc tải lại hồ sơ nếu bị xung đột.')
        self._track(Task(lambda: request(auth, f'devices/{key}', body)), done, failed)

    def show_telemetry(self):
        if not self.auth or self.mode != 'session' or self._leaving or not self._telemetry_path:
            self.window.hint.setText('Đăng nhập và mở phiên theo dõi để xem dữ liệu trên máy.')
            return
        from telemetry_history import TelemetryHistory
        from ui.telemetry_history import TelemetryHistoryDialog
        if self._telemetry_dialog is not None:
            self._telemetry_dialog.close()
        auth = self.auth
        history = TelemetryHistory(self._telemetry_path)
        dialog = TelemetryHistoryDialog(history, auth, lambda state: self._export_telemetry(auth, state), self.window)
        self._telemetry_dialog = dialog
        dialog.show()

    def _export_telemetry(self, auth, state):
        dialog = self._telemetry_dialog
        if self.auth is not auth or self._leaving or dialog is None or not dialog.isVisible() or not dialog.export.isEnabled():
            return
        path, _ = QFileDialog.getSaveFileName(dialog, 'Xuất tóm tắt dữ liệu trên máy', 'du-lieu-tren-may.json', 'JSON (*.json)')
        if not path or self.auth is not auth or self._leaving or not dialog.isVisible():
            return
        dialog.exporting(True, 'Đang xuất tóm tắt…')
        def done(count):
            if self.auth is auth and dialog.isVisible():
                dialog.exporting(False, f'Đã xuất {count} mục theo bộ lọc.')
        def failed(error):
            if self.auth is auth and dialog.isVisible():
                dialog.exporting(False, 'Chưa xuất được file. Kiểm tra thư mục đích và dung lượng trống rồi thử lại.')
        self._track(Task(lambda: dialog.history.export_history(auth, path, state)), done, failed)

    def _progress_queue(self):
        if self._commands is None:
            from command_outbox import CommandOutbox
            self._commands = CommandOutbox(os.path.join(os.path.dirname(os.path.abspath(self.opts.outbox)), 'commands.db'))
        return self._commands

    @Slot(dict)
    def _remember_progress_episode(self, event):
        if self.auth and self.mode == 'session' and not self._leaving and str(event.get('userId')) == str(self.auth.user_id):
            self._progress_queue().remember_episode(self.auth, event)

    def _sync_commands(self):
        if not self.auth or self._leaving or self.mode != 'session' or self._command_busy:
            return
        auth, stop = self.auth, self._command_stop
        self._command_busy = True

        def finished(result):
            self._command_busy = False
            if self.auth is auth and self._progress_dialog is not None and self._progress_dialog.isVisible():
                self._progress_dialog.refresh()

        def flush():
            from workspace_setup import WorkspaceSetup
            setup = WorkspaceSetup(self._workspace_profiles().path)
            setup.flush(auth, machine_device_id(), stop)
            if self._commands is not None and not stop.is_set():
                self._commands.flush(auth, stop)

        self._track(Task(flush), finished, finished)

    def show_progress(self):
        if not self.auth or self.mode != 'session':
            self.window.hint.setText('Đăng nhập để ghi nhận nghỉ và phản hồi. Dữ liệu chờ gửi thuộc riêng tài khoản đã tạo.')
            return
        from ui.progress_view import ProgressDialog
        if self._progress_dialog is not None:
            self._progress_dialog.close()
        auth = self.auth
        try:
            dialog = ProgressDialog(self._progress_queue(), auth, machine_device_id(), self._sync_commands, self.window, self._resolve_commands,
                                    lambda state: self._export_command_history(auth, state))
        except (OSError, ValueError, sqlite3.Error):
            self.window.hint.setText('Chưa đọc được lịch sử nghỉ/phản hồi. Kiểm tra dung lượng trống và quyền ghi trên máy rồi thử lại.')
            return
        self._progress_dialog = dialog
        dialog.show()
        self._sync_commands()

        def read_goals():
            today = datetime.now(timezone(timedelta(hours=7))).date()
            query = urllib.parse.urlencode(dict(from_=today.isoformat(), to=(today + timedelta(days=1)).isoformat(), page=0, size=100)).replace('from_=', 'from=')
            request = urllib.request.Request(auth.base_url + '/api/v1/config/me/goals?' + query)
            with auth.open(request, timeout=5) as response:
                return json.load(response)

        def received(data):
            if self.auth is not auth or not dialog.isVisible():
                return
            items = data.get('items', [])
            messages = [f"{'Tỷ lệ ngồi sai tối đa' if g['type'] == 'BAD_RATIO_MAX' else 'Số lần nghỉ tối thiểu'}: {g['target']}" for g in items if g['status'] == 'ACTIVE']
            dialog.goals.setText('Mục tiêu hôm nay: ' + ('; '.join(messages) if messages else 'chưa đặt. Đặt mục tiêu trên web.'))

        def unavailable(error):
            if self.auth is auth and dialog.isVisible():
                dialog.goals.setText('Chưa lấy được mục tiêu. Bạn vẫn có thể ghi nhận nghỉ/phản hồi để gửi bù.')

        self._track(Task(read_goals), received, unavailable)

    def _export_command_history(self, auth, state):
        if self.auth is not auth or self.mode != 'session' or self._leaving:
            return
        dialog = self._progress_dialog
        if dialog is None or not dialog.isVisible() or not dialog.history.export.isEnabled():
            return
        path, _ = QFileDialog.getSaveFileName(dialog, 'Xuất lịch sử nghỉ và phản hồi', 'lich-su-nghi-phan-hoi.json', 'JSON (*.json)')
        if not path or self.auth is not auth or self._leaving or not dialog.isVisible():
            return
        history = dialog.history
        history.exporting(True, 'Đang xuất lịch sử của tài khoản tại máy chủ này…')
        queue = self._progress_queue()

        def done(result):
            if self.auth is auth and dialog.isVisible():
                history.exporting(False, f'Đã xuất {result} thao tác. File chỉ chứa lịch sử nghỉ và phản hồi trên máy.')

        def failed(error):
            if self.auth is auth and dialog.isVisible():
                history.exporting(False, 'Chưa xuất được file. Kiểm tra thư mục đích và dung lượng trống rồi thử lại.')

        self._track(Task(lambda: queue.export_history(auth, path, state)), done, failed)

    def _resolve_commands(self):
        if not self.auth or self._command_busy:
            return
        auth = self.auth
        self._command_busy = True

        def done(result):
            self._command_busy = False
            if self.auth is auth and self._progress_dialog is not None and self._progress_dialog.isVisible():
                self._progress_dialog.refresh()
                if isinstance(result, Exception):
                    self._progress_dialog.status.setText('Chưa đối soát được với máy chủ. Các thao tác chờ vẫn được giữ.')

        self._track(Task(lambda: self._commands.resolve_failed(auth)), done, done)

    def request_recalibrate(self):
        if self.engine is not None and self.mode != "login":
            self.engine.request_recalibrate()

    def request_skip_front(self):
        if self.engine is not None and self.mode != "login":
            self.engine.request_skip_front()

    # ---------------------------------------------------------------- camera
    def request_stream(self, camera):
        if self.mode != "session" or self._leaving or self.engine is None:
            return
        engine = self.engine
        ffmpeg = rtsp_base = None
        if camera:
            from ui.setup_view import media_rtsp_base, preferences
            settings = preferences()
            rtsp_base = media_rtsp_base(settings, self.base_url, self.opts.stream_rtsp_base)
            ffmpeg = str(settings.value("ffmpeg", self.opts.ffmpeg))
            if not shutil.which(ffmpeg):
                ffmpeg, _ = QFileDialog.getOpenFileName(self.window,
                    "Chọn ffmpeg.exe để truyền hình camera", "", "FFmpeg (ffmpeg.exe)")
                if not ffmpeg:
                    self.window.stream_note.setText("Chưa chọn công cụ truyền hình; camera chưa được chia sẻ.")
                    return
                if os.path.basename(ffmpeg).lower() != "ffmpeg.exe":
                    self.window.stream_note.setText("Chọn đúng tệp ffmpeg.exe rồi thử lại.")
                    return
                settings.setValue("ffmpeg", ffmpeg)
        if self.engine is not engine or self.mode != "session" or self._leaving:
            return
        organization = bool(camera and self.window.stream_org.isEnabled() and self.window.stream_org.isChecked())
        engine.request_stream(camera, ffmpeg, organization, rtsp_base=rtsp_base)
        if camera:
            cameras = ("side", "front") if camera == "both" else (camera,)
            self.window.set_stream(dict(states=dict.fromkeys(cameras, "connecting"), organizationSharing=organization,
                frontAvailable=self.window.stream_camera.model().item(1).isEnabled(),
                organizationAvailable=bool(getattr(getattr(engine, "auth", None), "org_id", None))), True)

    def _on_frame(self, frame):
        if self._leaving or self.mode == "login":
            return
        if self.camera.isVisible():
            self.camera.show_frame(frame)
        if self.window.panel_stack.currentWidget() is self.window.calib_view:
            self.window.calib_view.show_frame(frame)

    def open_camera(self):
        if self.engine is not None:
            self.engine.want_frames = True
        self.camera.show()
        self.camera.raise_()

    def _camera_closed(self):
        if self.engine is not None:
            self.engine.want_frames = self.window.panel_stack.currentWidget() is self.window.calib_view
