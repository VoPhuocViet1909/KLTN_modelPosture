"""
Desktop App có giao diện (PySide6). Điểm vào mới; realtime_app.py vẫn là bản dòng lệnh (CLI).

  python app.py --side 1 --front 0
  python app.py --side-video hong.mp4 --front -1          # chạy thử trên video

Cửa sổ chính không hiện camera; nút "Xem camera" mở khung hình có vẽ khung xương. Đóng cửa sổ = thu xuống khay,
thoát bằng menu khay.
"""
import argparse
import os
import sys

os.environ.setdefault("OPENCV_LOG_LEVEL", "OFF")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication

from engine import APP_DIR, EngineOptions
from ui.app_icon import app_icon, set_windows_app_id
from ui.controller import AppController
from ui.camera_setup import CameraSetupDialog
from ui.setup_view import preferences
from ui.theme import apply_theme


def parse_args(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--side", default=None, help="cam hông ~90°: số webcam hoặc link điện thoại")
    ap.add_argument("--front", default=None, help="cam laptop chính diện: số webcam hoặc link, -1 = tắt")
    ap.add_argument("--side-video", default=None)
    ap.add_argument("--front-video", default=None)
    ap.add_argument("--config", default=os.path.join(APP_DIR, "app_config.json"))
    ap.add_argument("--events", default=os.path.join(APP_DIR, "out", "events.jsonl"))
    ap.add_argument("--metrics-out", default=os.path.join(APP_DIR, "out", "metrics.jsonl"))
    ap.add_argument("--outbox", default=os.path.join(APP_DIR, "out", "outbox.db"))
    ap.add_argument("--no-face", action="store_true", help="không dùng Face Landmarker, đo bằng khoảng cách 2 mắt")
    ap.add_argument("--max-sec", type=float, default=None, help="dừng sau N giây (kiểm thử)")
    ap.add_argument("--api-base-url", default=None,
                    help="địa chỉ backend (ưu tiên hơn api_base_url trong app_config.json), vd http://localhost:8080")
    return ap.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)
    set_windows_app_id()                                   # trước QApplication: taskbar hiện icon app, không phải icon Python
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Posture Monitor")
    app.setWindowIcon(app_icon())                          # mọi cửa sổ (thiết lập camera, đăng nhập, chính)
    app.setQuitOnLastWindowClosed(False)
    settings = preferences()
    configured = settings.value("configured", False, type=bool)
    automatic = a.side is None and not a.side_video
    first_run = not configured and automatic
    side = a.side if a.side is not None else str(settings.value("side", "0" if first_run else "1"))
    front = a.front if a.front is not None else str(settings.value("front", "-1" if first_run else "0"))
    server = a.api_base_url or settings.value("server")
    distance_choice = None
    if first_run:
        apply_theme(app)
        setup = CameraSetupDialog(side, front)
        if setup.exec() != CameraSetupDialog.Accepted:
            return 0
        side, front = setup.result_values
        distance_choice = setup.distance_choice
        setup.deleteLater()
    opts = EngineOptions(side=side, front=front, side_video=a.side_video, front_video=a.front_video,
                         config=a.config, events=a.events, metrics_out=a.metrics_out, outbox=a.outbox,
                         no_face=a.no_face, max_sec=a.max_sec, distance_choice=distance_choice)
    ctl = AppController(app, opts, base_url=server, cli_cameras=a.side is not None or a.front is not None)
    ctl.start(local_by_default=first_run or (configured and automatic and a.api_base_url is None))
    code = app.exec()
    # Finalize Qt before Python tears down controller/widget reference cycles.
    app.shutdown()
    return code


if __name__ == "__main__":
    sys.exit(main())
