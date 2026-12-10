"""Exercise app.main with fresh or saved settings, synthetic webcam images and the real Qt/ONNX pipeline."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from PySide6.QtCore import QSettings, QTimer

import app
import engine
from fake_pose import front_landmarks, side_landmarks, write_config
from ui import camera_setup


def main(mode):
    front = mode in ("dual", "ruler")
    lose_front = Event()
    lost = Event()
    observed = []
    errors = []

    class Webcam:
        def __init__(self, role):
            self.role = role
            self.frame = 0

        def isOpened(self):
            return True

        def read(self):
            time.sleep(0.024)
            self.frame += 1
            image = np.full((320, 320, 3), 75 + self.frame % 100, dtype=np.uint8)
            image[0, 0] = self.role
            disconnected = (lost.is_set() and self.role == 0) or (lose_front.is_set() and self.role == 1)
            return not disconnected, image

        def get(self, _prop):
            return 30

        def release(self):
            pass

    class Pose:
        det = None

        def __init__(self, _task_path):
            pass

        def __call__(self, image, _ts):
            return (front_landmarks(), None) if image[0, 0, 0] == 1 else side_landmarks(0)

    camera_dialog = app.CameraSetupDialog
    capture_snapshot = camera_setup.snapshot

    class AutomatedCameraDialog(camera_dialog):
        def exec(self):
            observed.append("setup")
            def check_front():
                self.front.setCurrentText("1")
                self.check.click()

            choose = self.ruler_option if mode == "ruler" else self.default_option
            finish = [check_front, self.next.click, choose.click] if front else [self.skip.click]
            steps = iter([self.next.click, self.next.click, *finish])
            next_action = next(steps, None)

            def drive():
                nonlocal next_action
                if self.task is None and next_action is not None:
                    action, next_action = next_action, next(steps, None)
                    action()
                if self.isVisible():
                    QTimer.singleShot(20, drive)

            QTimer.singleShot(0, drive)
            watchdog = QTimer(self, singleShot=True, interval=8000)
            watchdog.timeout.connect(self.reject)
            watchdog.start()
            return super().exec()

    class Controller(app.AppController):
        def start(self, **kwargs):
            super().start(**kwargs)
            self.window.resize(540, 820)
            self.bridge.error.connect(self.record_error)
            self.bridge.state.connect(self.observe)
            self.bridge.ruler.connect(self.ruler)
            self.bridge.finished.connect(self.finished)
            QTimer.singleShot(38000, self.app.quit)

        def ruler(self, status):
            if mode != "ruler":
                return
            dialog = self._distance_dialog
            if status["phase"] == "ready" and "ruler-input" not in observed:
                assert dialog is not None
                dialog.cm.setText("60")
                dialog.start.click()
                observed.append("ruler-input")
            if status["phase"] == "collecting" and status["progress"] > 20 and "ruler-loss" not in observed:
                lose_front.set()
            if status["phase"] == "result" and "ruler-verified" not in observed:
                assert "60 cm" in dialog.feedback.text()
                assert "ruler-loss" in observed
                observed.append("ruler-verified")
                dialog.save.click()

        def record_error(self, error):
            errors.append(error)

        def observe(self, state):
            if (state["state"] == "CALIBRATING" and (state.get("calib") or {}).get("checks")
                    and self.window.calib_view.preview.images and "calibrating" not in observed):
                observed.append("calibrating")
            if state["state"] == "GOOD" and "monitoring" not in observed:
                assert self.mode == "local" and not self.base_url
                assert self.opts.front == ("1" if front else "-1")
                assert bool(state["frontSkipped"]) is not front
                observed.append("monitoring")
                lost.set()
            elif state["state"] == "GOOD" and "retry" in observed:
                observed.append("recovered")
                self.app.quit()

        def finished(self, reason, _stats):
            if reason == "camera_lost":
                dialog = self._distance_dialog
                if dialog is not None and lose_front.is_set():
                    assert dialog.cm.text() == "60" and "Mất hình camera trước" in dialog.feedback.text()
                    observed.append("ruler-loss")
                    lose_front.clear()
                    dialog.start.click()
                    return
                assert self.window.btn_retry.isVisible()
                assert self.window.badge.text.text() == "Mất kết nối camera"
                observed.append("retry")
                lost.clear()
                self.window.btn_retry.click()

    with tempfile.TemporaryDirectory(prefix="kltn-first-monitoring-") as temp:
        root = Path(temp)
        def preferences():
            return QSettings(str(root / "prefs.ini"), QSettings.IniFormat)

        if mode == "saved":
            settings = preferences()
            settings.setValue("configured", True)
            settings.setValue("side", "0")
            settings.setValue("front", "-1")
            settings.sync()
        config = write_config(str(root / "app.json"), notify_sound=False, notify_popup=False, notify_toast=False)
        with (patch.object(app, "preferences", preferences),
              patch.object(camera_setup, "preferences", preferences),
              patch.object(camera_setup, "snapshot", side_effect=lambda i, capture=None: capture_snapshot(i, Webcam)),
              patch.object(app, "CameraSetupDialog", AutomatedCameraDialog),
              patch.object(app, "AppController", Controller),
              patch.object(engine.PostureEngine, "_open_role", lambda self, _source, role: Webcam(int(role == "front"))),
              patch.object(engine.PostureEngine, "CAMERA_LOSS_SEC", 0.2),
              patch.object(engine, "PoseDetector", Pose)):
            assert app.main(["--config", config, "--no-face", "--events", str(root / "events.jsonl"),
                             "--metrics-out", str(root / "metrics.jsonl"), "--outbox", str(root / "outbox.db")]) == 0
        expected = ["setup"] if mode != "saved" else []
        if mode == "ruler":
            expected += ["ruler-input", "ruler-loss", "ruler-verified"]
            assert len(errors) == 2 and "Mất hình camera trước" in errors[0]
        else:
            assert len(errors) == 1
        assert observed == expected + ["calibrating", "monitoring", "retry", "recovered"], observed
        assert "Mất hình camera hông" in errors[-1], errors
        assert not preferences().contains("server")
    print(f"PASS {mode}: calibration preview, offline monitoring, frame loss and retry")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("side", "dual", "saved", "ruler"))
    main(parser.parse_args().mode)
