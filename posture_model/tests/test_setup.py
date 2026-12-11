"""Run with Python to exercise the camera wizard and controller without physical devices."""
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from alerts import machine_device_id
from engine import EngineOptions
import ui.camera_setup as camera_setup
from ui.controller import AppController
from ui.distance_setup import DistanceSetupDialog
from ui.setup_view import validate_server
from ui.theme import apply_theme


def wait_for(check, iterations=250):
    for _ in range(iterations):
        if check():
            return
        QTest.qWait(20)
    raise AssertionError("Timed out waiting for Qt")


def main():
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    opened = []
    unavailable = {0, 9}

    class Capture:
        def __init__(self, index):
            self.index = index
            self.closed = False
            opened.append(self)

        def isOpened(self):
            return True

        def read(self):
            return self.index not in unavailable, np.full((48, 64, 3), 60, np.uint8)

        def release(self):
            self.closed = True

    def snapshot(index, capture=None):
        return capture_snapshot(index, Capture)

    capture_snapshot = camera_setup.snapshot
    from recording import check_cams
    from recording.capture import CamConfig
    with patch.object(check_cams, "load_profile", lambda: {"side": CamConfig("MSMF", "MJPG", (1280, 720))}):
        assert callable(camera_setup.profile_opener("side"))                   # xem trước giống engine
        assert camera_setup.profile_opener("front") is None                    # vai trò chưa có profile: như cũ
    assert validate_server("http://127.0.0.1:8080/") == "http://127.0.0.1:8080"
    assert validate_server("") == ""
    for bad in ("http://host:bad", "file:///secret", "http://user:pass@host", "http://host/api"):
        try:
            validate_server(bad)
        except ValueError:
            continue
        raise AssertionError(bad)

    with tempfile.TemporaryDirectory() as tmp:
        settings = QSettings(str(Path(tmp) / "prefs.ini"), QSettings.IniFormat)
        with patch.object(camera_setup, "preferences", return_value=settings), patch.object(camera_setup, "snapshot", snapshot):
            dialog = camera_setup.CameraSetupDialog("0", "-1")
            dialog.show()
            dialog.next.click()
            dialog.reject()
            assert dialog.isVisible(), "The preview worker still owns the capture"
            wait_for(lambda: dialog.task is None)
            assert "Chưa lấy được hình từ camera hông" in dialog.error.text()
            assert dialog.check.text() == "Thử lại"
            assert dialog.back.text() == "Chọn camera khác"
            assert not dialog.next.isEnabled()
            assert not settings.contains("configured")

            # Retry the selected device after it is available again.
            unavailable.remove(0)
            dialog.check.click()
            wait_for(lambda: dialog.next.isEnabled())
            assert dialog.image.images
            side_image = dialog.image.images[0]
            dialog.next.click()
            assert dialog.skip.isVisible() and camera_setup.SKIP_FRONT in dialog.skip_note.text()
            before_duplicate = len(opened)
            dialog.front.setCurrentText("00")
            dialog.check.click()
            assert "đang dùng làm camera hông" in dialog.error.text()
            assert len(opened) == before_duplicate
            dialog.front.setCurrentText("9")
            dialog.check.click()
            wait_for(lambda: dialog.task is None)
            assert "Chưa lấy được hình từ camera trước" in dialog.error.text()
            dialog.back.click()
            assert dialog.image.images == [side_image]
            dialog.next.click()
            dialog.skip.click()
            assert dialog.result_values == ("0", "-1")
            assert settings.value("configured", type=bool)
            assert settings.value("front") == "-1"
            assert not settings.contains("server"), "Camera setup can complete offline"

            dual = camera_setup.CameraSetupDialog("0", "1")
            dual.show()
            dual.next.click()
            wait_for(lambda: dual.next.isEnabled())
            dual.next.click()
            dual.check.click()
            wait_for(lambda: dual.next.isEnabled())
            assert dual.image.images
            dual.next.click()
            assert dual.ruler_option.isVisible() and dual.default_option.isVisible()
            dual.go_back()
            assert dual.image.images
            dual.next.click()
            dual.default_option.click()
            assert dual.distance_choice == "default"
            assert dual.result_values == ("0", "1") and settings.value("front") == "1"
            assert all(c.closed for c in opened)

        ruler = DistanceSetupDialog()
        actions = []
        ruler.requested.connect(lambda action, value: actions.append((action, value)))
        ruler.show()
        ruler.cm.setText("0")
        ruler.start.click()
        assert not actions and "20 đến 150" in ruler.feedback.text()
        ruler.cm.setText("60,5")
        ruler.start.click()
        assert actions == [("start", 60.5)] and ruler.progress.isVisible()
        ruler.update_view(dict(phase="failed", note="Chưa thấy rõ mắt."))
        assert ruler.cm.text() == "60,5" and ruler.start.text() == "Thử lại"
        ruler.start.click()
        ruler.update_view(dict(phase="result", known_cm=60.5, preview=72, persistent=False))
        assert "Đã hiệu chỉnh ở 60,5 cm" in ruler.feedback.text() and "72 cm" in ruler.feedback.text()
        ruler.reject()
        assert not any(action == "save" for action, _ in actions)

        ctl = AppController(app, EngineOptions(), store=None)
        restarted = []
        ctl._on_local = lambda: restarted.append("local")
        with patch.object(ctl.tray, "show"):
            ctl.start(local_by_default=True)
        assert restarted == ["local"]
        ctl.mode = "local"
        assert ctl.window.btn_logout.isHidden()

        class AcceptedSetup:
            Accepted = 1
            result_values = ("3", "-1")
            distance_choice = None
            checked_cameras = ("3", "-1", "2026-12-10T00:00:00Z")

            def __init__(self, *args):
                pass

            def exec(self):
                return self.Accepted

            def deleteLater(self):
                pass

        class CancelledSetup(AcceptedSetup):
            def exec(self):
                return 0

        with patch.object(camera_setup, "CameraSetupDialog", AcceptedSetup):
            ctl.configure_devices()
        assert (ctl.opts.side, ctl.opts.front) == ("3", "-1")
        assert restarted == ["local", "local"] and not ctl._leaving and ctl.window.btn_setup.isEnabled()
        with patch.object(camera_setup, "CameraSetupDialog", CancelledSetup):
            ctl.configure_devices()
        assert ctl.opts.side == "3"
        ctl.window.show_status()
        ctl._on_error("Mất hình camera trước.")
        ctl._on_finished("camera_lost", {})
        assert ctl.window.btn_retry.isVisible()
        assert "Mất hình camera trước" in ctl.window.hint.text()
        ctl.window.btn_retry.click()
        assert restarted == ["local"] * 4

        auth = SimpleNamespace(base_url="http://localhost:8080", user_id="setup-test-owner")
        from workspace_profiles import WorkspaceProfiles
        profiles = WorkspaceProfiles(str(Path(tmp) / "profiles.db"))
        ctl._workspace_profiles = lambda: profiles
        ctl.auth, ctl.remember, ctl.mode = auth, True, "session"
        ctl._start_session = lambda a, r: restarted.append((a, r))
        with patch.object(camera_setup, "CameraSetupDialog", AcceptedSetup):
            ctl.configure_devices()
        assert restarted[-1] == (auth, True) and ctl.auth is auth
        assert profiles.cameras(auth, machine_device_id(), None)["side"] == "3"
        # Camera gõ trên dòng lệnh thắng hồ sơ cũ (10/12/2026: hồ sơ side=1/front=0 đè --side 0 --front 1).
        started = []
        session_auth = SimpleNamespace(base_url=auth.base_url, user_id=auth.user_id, email="a@b.c", name="A")
        profiles.save_cameras(session_auth, machine_device_id(), None, "1", "0")
        tips, ctl.notifier.tips = ctl.notifier.tips, None
        with patch.dict(sys.modules, {"config_sync": SimpleNamespace(ConfigSync=lambda a: None)}), \
                patch.object(ctl, "_run_engine", lambda o, *a: started.append((o.side, o.front))), \
                patch.object(ctl, "_sync_commands", lambda: None), \
                patch.object(ctl, "_user_outbox", lambda a: str(Path(tmp) / "outbox.db")), \
                patch.object(ctl, "_research_db", lambda a: str(Path(tmp) / "research.db")):
            ctl.opts = EngineOptions(side="0", front="1")
            ctl.cli_cameras = False
            AppController._start_session(ctl, session_auth, True)
            assert started[-1] == ("1", "0")                                       # không có lệnh: theo hồ sơ
            ctl.cli_cameras = True
            AppController._start_session(ctl, session_auth, True)
            assert started[-1] == ("0", "1")                                       # có lệnh: theo lệnh
            saved = profiles.cameras(session_auth, machine_device_id(), None)
            assert (saved["side"], saved["front"]) == ("0", "1")                   # và ghi lại hồ sơ
            AppController._start_session(ctl, session_auth, True)                  # mở lại phiên (sau khi lưu thước)
            assert started[-1] == ("0", "1")
        ctl.notifier.tips = tips
        ctl.cli_cameras = False
        ctl._leaving = True
        previous = ctl.window.hint.text()
        ctl._on_error("Lỗi cũ")
        assert ctl.window.hint.text() == previous

        # Đăng xuất từ cửa sổ chính, kể cả khi engine đã dừng và máy chủ không phản hồi.
        ctl._leaving = False
        ctl.tray.set_mode("session")
        assert ctl.window.btn_logout.isVisible()
        QTimer.singleShot(0, lambda: QTest.keyClick(app.activeModalWidget(), Qt.Key_Escape))
        ctl.window.btn_logout.click()
        assert ctl.auth is session_auth and not ctl._leaving
        release = Event()
        calls = []

        def logout_offline():
            calls.append("logout")
            release.wait(5)
            return False

        session_auth.logout = logout_offline
        ctl.store = SimpleNamespace(clear=lambda: calls.append("clear"))
        QTimer.singleShot(0, lambda: next(
            button for button in app.activeModalWidget().buttons() if button.text() == "Đăng xuất"
        ).click())
        ctl.window.btn_logout.click()
        try:
            assert ctl._leaving and not ctl.window.btn_logout.isEnabled()
            assert ctl.window.btn_logout.text() == "Đang đăng xuất…" and not ctl.tray.act_logout.isEnabled()
            ctl.logout()
            wait_for(lambda: calls == ["logout"])
        finally:
            release.set()
        wait_for(lambda: ctl.window.on_login_page())
        assert calls == ["logout", "clear"] and ctl.auth is None
        assert ctl.window.btn_logout.isHidden() and not ctl.tray.act_logout.isVisible()
        ctl.tray.set_mode("session")
        assert ctl.tray.act_logout.isEnabled()
        ctl.tray.set_mode("login")
        ctl.app.aboutToQuit.disconnect(ctl._shutdown)
        ctl._shutdown()
        for widget in (dialog, dual, ruler, ctl.window, ctl.camera, ctl.tray, ctl.tray.menu):
            widget.deleteLater()
        ctl.deleteLater()
    app.shutdown()
    print("PASS: camera setup, saved selections, offline start and reconnect, window logout and cancellation")


if __name__ == "__main__":
    main()
