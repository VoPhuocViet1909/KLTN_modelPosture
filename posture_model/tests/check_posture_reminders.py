"""Kiểm tra cửa sổ Qt với đồng hồ mô phỏng và tùy chọn lưu bằng chứng PNG."""
import os
from pathlib import Path
import sys
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from alerts import AlertTracker
from engine import EngineOptions, PostureEngine
from ui.controller import AppController
from ui.theme import apply_theme


class Scenario:
    def __init__(self, controller):
        self.controller = controller
        self.engine = PostureEngine(EngineOptions(), notifier=controller.notifier)
        self.neck, self.shoulder, self.distance = self.engine.trackers = tuple(
            AlertTracker(group) for group in ("NECK_TRUNK", "SHOULDER_TILT", "TOO_CLOSE")
        )

    def step(self, now, *, neck=True, label="SLOUCH", shoulder=False, distance=False):
        neck_events = self.neck.update(neck, now)
        self.neck.observe_label(label if neck is True else None, recovering=neck is False)
        events = neck_events + self.shoulder.update(shoulder, now) + self.distance.update(distance, now)
        for event in events:
            self.engine._notify_local(event)
        bad = any(tracker.status in ("BAD", "CANH BAO") for tracker in self.engine.trackers)
        self.controller.bridge.state.emit(dict(
            state="BAD" if bad else "GOOD", neck=self.neck.status, tilt=self.shoulder.status,
            distance=self.distance.status, postureClass=label if self.neck.status in ("BAD", "CANH BAO") else None,
            distanceCm=46 if distance else 62, sittingSec=now,
            postureReminders={t.alert_type: self.engine._reminder_state(t) for t in self.engine.trackers if t.alerting}
        ))
        QApplication.processEvents()
        return events


def main(output=None):
    app = QApplication([])
    apply_theme(app)
    ctl = AppController(app, EngineOptions(), store=None, auto_resume=False)
    window = ctl.window
    ctl.mode = "local"
    ctl.cfg.values.update(notify_toast=False, notify_sound=True, notify_popup=False)
    window.show_status()
    window.resize(480, 850)
    ctl.show_window()

    def capture(name):
        QTest.qWait(25)
        if output:
            output.mkdir(parents=True, exist_ok=True)
            assert window.grab().save(str(output / name))

    def banner(title):
        assert window.banner.isVisible() and window.banner.title.text() == title
        assert not window.banner._timer.isActive()

    def beeps(sound, *levels):
        assert [call.args[0] for call in sound.call_args_list] == list(levels)

    with patch("ui.controller.beep") as sound:
        run = Scenario(ctl)
        run.step(0)
        assert "Gù lưng\nThử ngồi thẳng lại" in window.hint.text() and window.banner.isHidden()
        run.step(4.99)
        assert window.banner.isHidden()
        run.step(5)
        banner("Gù lưng")
        run.step(244.99)
        banner("Gù lưng")
        run.step(245)
        banner("Gù lưng · Nhắc lần 2")
        assert "Lưng bạn vẫn đang khom." in window.banner.body.text()
        run.step(250, shoulder=True)
        assert run.shoulder.reminder_number == 0
        assert "Lệch vai\nThả lỏng và đưa hai vai về ngang nhau." in window.hint.text()
        run.step(255, shoulder=True)
        assert run.shoulder.reminder_number == 1
        banner("Gù lưng · Nhắc lần 2")
        assert "Gù lưng · Nhắc lần 2" in window.hint.text()
        capture("two-alerts.png")
        beeps(sound, "MEDIUM")

        window.close()
        assert window.isHidden()
        run.step(260)
        assert "Lệch vai" in window.hint.text()
        run.step(263)
        assert "Lệch vai" not in window.hint.text()
        ctl.show_window()
        banner("Gù lưng · Nhắc lần 2")
        capture("back-only.png")
        beeps(sound, "MEDIUM")
        window.resize(400, 400)
        QTest.qWait(25)
        assert window.centralWidget().horizontalScrollBar().maximum() == 0
        window.resize(480, 850)
        run.step(484.99)
        banner("Gù lưng · Nhắc lần 2")
        run.step(485)
        banner("Gù lưng · Nhắc lần 3")
        QTest.qWait(25)
        beeps(sound, "MEDIUM", "HIGH")

        run.step(486, neck=False)
        run.step(489, neck=False)
        assert window.banner.isHidden() and not window.hint.text()
        run.step(490)
        run.step(495)
        banner("Gù lưng")
        assert run.neck.reminder_number == 1

        run.step(496, neck=False)
        run.step(499, neck=False)
        run.step(500)
        events = run.step(505)
        assert events[0]["notify"] is False and run.neck.reminder_number == 0
        assert window.banner.isHidden() and "Gù lưng" in window.hint.text()
        beeps(sound, "MEDIUM", "HIGH")

        ctl.cfg.values["notify_sound"] = False
        window.clear_notices()
        run = Scenario(ctl)
        run.step(0, label="FORWARD_HEAD")
        run.step(5, label="FORWARD_HEAD")
        run.step(10)
        run.step(245)
        banner("Cổ và lưng · Nhắc lần 2")
        assert window.banner.body.text() == "Hiện tại: gù lưng. Thử ngồi thẳng lại."
        assert window.banner.title.text() in window.hint.text()
        run.step(246, label=None)
        banner("Tư thế cổ và lưng · Nhắc lần 2")
        assert "Hãy kiểm tra lại tư thế cổ và lưng." in window.hint.text()
        run.step(247)
        banner("Cổ và lưng · Nhắc lần 2")
        beeps(sound, "MEDIUM", "HIGH")

        window.clear_notices()
        run = Scenario(ctl)
        run.step(0, neck=False, shoulder=True)
        run.step(5, shoulder=True)
        banner("Lệch vai")
        run.step(10, shoulder=True, distance=True)
        banner("Lệch vai")     # Cùng lần nhắc, giữ lỗi đang hiện dù cổ/thân đứng trước trong danh sách.
        run.step(15, shoulder=True, distance=True)
        run.step(245, shoulder=True, distance=True)
        run.step(250, shoulder=True, distance=True)
        run.step(255, distance=True)
        banner("Lệch vai · Nhắc lần 2")
        run.step(258, distance=True)
        banner("Gù lưng · Nhắc lần 2")
        assert "quá gần màn hình · Nhắc lần 2" in window.hint.text()
        assert "Lệch vai" not in window.hint.text()
        beeps(sound, "MEDIUM", "HIGH")

    ctl.app.aboutToQuit.disconnect(ctl._shutdown)
    ctl._shutdown()
    for widget in (window, ctl.camera, ctl.tray, ctl.tray.menu):
        widget.deleteLater()
    ctl.deleteLater()
    app.shutdown()
    print("PASS: concurrent alerts, tie priority, timing, label changes, reset/cooldown, narrow window, tray and sound routing")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
