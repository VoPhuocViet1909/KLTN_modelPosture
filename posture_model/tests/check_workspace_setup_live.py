"""Replay actual Qt, engine and Gateway paths with generated video and synthetic landmarks."""
import argparse
import getpass
import json
import sys
import time
import urllib.error
import uuid
from threading import Event
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import engine
import ui.controller as desktop
import ui.setup_view as setup_view
from alerts import machine_device_id
from api_session import ApiSession
from fake_pose import FakePoseDetector, write_config
from workspace_profiles import CAMERA_DEFAULTS, request


def wait_until(predicate, seconds=35):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        QTest.qWait(50)
    raise RuntimeError('Desktop hoặc Gateway chưa đạt trạng thái mong đợi')


class ReplayCamera:
    def __init__(self, clip):
        self.capture = cv2.VideoCapture(str(clip))

    def isOpened(self):
        return self.capture.isOpened()

    def get(self, prop):
        return self.capture.get(prop)

    def release(self):
        return self.capture.release()

    def read(self):
        time.sleep(0.035)
        ok, frame = self.capture.read()
        if not ok:
            self.capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
            return self.capture.read()
        return ok, frame


def install_replay(clip, bad_pose):
    writer = cv2.VideoWriter(str(clip), cv2.VideoWriter_fourcc(*"MJPG"), 30, (320, 240))
    if not writer.isOpened():
        raise RuntimeError('Không tạo được video fixture MJPG')
    for frame in range(90):
        writer.write(np.full((240, 320, 3), 35 + 2 * frame, np.uint8))
    writer.release()

    class Pose(FakePoseDetector):
        schedule = [(1e9, 55 if bad_pose else 0)]

    engine.PoseDetector = Pose
    engine.PostureEngine._open_role = lambda self, source, role: ReplayCamera(clip)
    snapshots = setup_view.snapshots
    setup_view.snapshots = lambda side, front: snapshots(side, front, capture=lambda index: ReplayCamera(clip))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase', choices=('fail', 'pass', 'change'), required=True)
    parser.add_argument('--state', type=Path, required=True, help='Thư mục riêng cho phiên thử, giữ qua ba giai đoạn')
    parser.add_argument('--base-url', default='http://127.0.0.1:8087')
    parser.add_argument('--email', required=True)
    parser.add_argument('--password-stdin', action='store_true')
    args = parser.parse_args()
    if args.base_url != 'http://127.0.0.1:8087':
        parser.error('Chỉ dùng stack demo local ở cổng 8087')
    state = args.state.resolve()
    state.mkdir(parents=True, exist_ok=True)
    if state == Path(desktop.APP_DIR).resolve():
        parser.error('Chọn thư mục riêng cho phiên chạy dùng dữ liệu mô phỏng')
    password = input() if args.password_stdin else getpass.getpass('Mật khẩu tài khoản kiểm thử: ')
    auth = ApiSession(args.base_url, args.email, password)
    device = machine_device_id()
    current = request(auth, f'devices/current?deviceId={device}')
    workspace = current['workspace']
    if not workspace or workspace['type'] != 'HOME':
        parser.error('Gán máy hiện tại vào hồ sơ Ở nhà của tài khoản kiểm thử trước')
    key = current['device']['deviceKey']
    path = f'workspaces/{workspace["workspaceId"]}/setup'
    first = request(auth, f'{path}?deviceKey={key}')
    if first['desk']['status'] != 'COMPLETE':
        parser.error('Xác nhận bàn ghế trong Dashboard trước')
    if args.phase == 'fail' and first['technical']['calibration']['status'] == 'COMPLETE':
        parser.error('Dùng hồ sơ Ở nhà chưa có lần hiệu chỉnh thành công')
    if args.phase == 'change' and first['technical']['calibration']['status'] != 'COMPLETE':
        parser.error('Chạy hết lượt pass trước khi đổi camera')

    disconnected = Event()
    blocked_write = Event()
    if args.phase == 'change':
        disconnected.set()
        open_request = auth.open

        def simulate_disconnect(req, timeout=5):
            if disconnected.is_set() and req.full_url.endswith('/setup/technical'):
                blocked_write.set()
                raise OSError('Simulated loss of Desktop connectivity')
            return open_request(req, timeout=timeout)

        auth.open = simulate_disconnect

    app = QApplication([])
    QSettings.setPath(QSettings.NativeFormat, QSettings.UserScope, str(state))
    CAMERA_DEFAULTS['calib_sec'] = 3
    desktop.APP_DIR = str(state)
    setup_view.iot_config.PATH = str(state / 'iot_config.json')
    install_replay(state / 'synthetic.avi', bad_pose=args.phase != 'pass')
    logfile = state / f'{args.phase}-events.jsonl'
    logfile.unlink(missing_ok=True)
    opts = engine.EngineOptions(side='0', front='-1', config=write_config(str(state / 'settings.json')),
                                events=str(logfile), metrics_out=str(state / 'metrics.jsonl'),
                                outbox=str(state / 'outbox.db'))
    controller = desktop.AppController(app, opts, base_url=args.base_url, store=None, auto_resume=False)
    controller._workspace_profiles().select(auth, device, workspace['workspaceId'], workspace['name'])
    controller._command_timer.stop()
    controller._start_session(auth, False)
    target = ('COMPLETE', 'COMPLETE') if args.phase == 'pass' else (
        ('RECHECK', 'RECHECK') if args.phase == 'change' else ('COMPLETE', 'PENDING'))

    def operate_setup_dialog():
        dialog = app.activeModalWidget()
        if not isinstance(dialog, setup_view.SetupDialog):
            QTimer.singleShot(30, operate_setup_dialog)
            return
        QTimer.singleShot(20000, dialog.reject)
        save = dialog.buttons.button(QDialogButtonBox.Save)
        if args.phase == 'change':
            dialog.side.setCurrentText('1')
            save.click()  # Confirm a new camera choice before making another check.
            return
        dialog.check.click()

        def save_checked():
            if dialog.checked_cameras and save.isEnabled():
                save.click()
            elif dialog.isVisible():
                QTimer.singleShot(30, save_checked)

        QTimer.singleShot(30, save_checked)

    def reached():
        events = [json.loads(line)['eventType'] for line in logfile.read_text().splitlines()] if logfile.exists() else []
        expected_event = {'fail': 'CALIBRATION_FAILED', 'pass': 'CALIBRATED'}.get(args.phase)
        if controller._leaving or (expected_event and expected_event not in events):
            return False
        controller._sync_commands()
        result = request(auth, f'{path}?deviceKey={key}')
        steps = result['technical']
        if disconnected.is_set() and blocked_write.is_set():
            assert steps == first['technical'], 'Gateway changed while the Desktop write was offline'
            disconnected.clear()
        if (steps['camera']['status'], steps['calibration']['status']) != target:
            return False
        assert result['desk'] == first['desk']
        if args.phase == 'change':
            assert blocked_write.is_set() and steps['generation'] != first['technical']['generation']
            old_calibration = first['technical']['calibration']
            try:
                request(auth, path + '/technical', dict(deviceId=device, generation=first['technical']['generation'],
                        action='CALIBRATION', operationId=str(uuid.uuid4()), occurredAt=old_calibration['confirmedAt']))
            except urllib.error.HTTPError as error:
                with error:
                    assert error.code == 409 and json.load(error)['code'] == 'SETUP_CAMERA_CHANGED'
            else:
                raise AssertionError('Backend accepted the old generation after reconnect')
            assert request(auth, f'{path}?deviceKey={key}') == result
            print('PASS offline camera change, reconnect and rejection of old calibration')
        print(json.dumps(dict(source='generated video and synthetic landmarks', phase=args.phase,
                              event=expected_event, result=result), ensure_ascii=False))
        return True

    try:
        wait_until(lambda: not any(task.isRunning() for task in controller._tasks))
        QTimer.singleShot(30, operate_setup_dialog)
        QTimer.singleShot(0, controller.configure_devices)
        wait_until(reached)
    finally:
        if (dialog := app.activeModalWidget()) is not None:
            dialog.close()
        controller._shutdown()
        auth.logout()


if __name__ == '__main__':
    main()
