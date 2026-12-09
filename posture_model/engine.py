"""
PostureEngine – lõi của Desktop App, tách khỏi cửa sổ OpenCV để giao diện nào cũng dùng được
(CLI `realtime_app.py` và giao diện Qt `app.py`).

Logic giữ nguyên bản cũ của realtime_app.py (model, quality, alerts, metrics, outbox, sender, config sync,
live publisher); file này chỉ gom vòng lặp vào một lớp, thêm start/stop và phát sự kiện qua EngineListener.

  engine = PostureEngine(opts, cfg=..., auth=..., config_sync=..., notifier=..., listener=...)
  engine.run()        # chạy ngay trong luồng hiện tại (CLI)
  engine.start()      # chạy trong luồng riêng, engine.stop() để dừng, engine.join() để chờ
  engine.request_recalibrate()
  engine.want_frames = True/False    # bật/tắt phát khung hình (mặc định tắt, nhẹ máy + riêng tư)

Mọi callback của EngineListener được gọi TRONG luồng của engine; giao diện Qt phải chuyển sang signal.
"""
import collections
import json
import math
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass, field

os.environ.setdefault("OPENCV_LOG_LEVEL", "OFF")
import cv2
import numpy as np
import onnxruntime as ort

import calibration
from alerts import AlertTracker, EventLog, PresenceTracker, Reminders
from app_config import AppConfig
from distance import EyeDistance
from distance_ruler import DistanceRuler, capture_backend, capture_identity, verified_camera
from live_stream import LivePublisher
from frame_guard import FrozenFrameGuard
from metrics import MetricsAggregator
from notifier import Notifier, NotifierBase
from outbox import Outbox
import posture_class
from posture_features import (FEATURES, apply_calibration, calibration_baseline, choose_side, facing_sign,
                              rula_frame_label, sequence_angles, shoulder_raise, shoulder_tilt, to_model_input)
from quality import ANGLE_KEYS, angles_ok, dist_ok
from realtime_posture import PoseDetector, draw_front, draw_side
from sender import Sender

HERE = os.path.dirname(os.path.abspath(__file__))                       # model, file .task (đi kèm app)
from runtime_paths import data_directory
APP_DIR = str(data_directory())

STATE_GOOD, STATE_BAD, STATE_AWAY, STATE_CALIBRATING = "GOOD", "BAD", "AWAY", "CALIBRATING"


class EngineError(RuntimeError):
    """Lỗi không thể bắt đầu (không mở được camera...). Thông điệp hiển thị được cho người dùng."""


class EngineListener:
    """Giao diện nhận sự kiện từ engine. Mọi hàm mặc định không làm gì."""

    def on_frame(self, frame):
        """Chỉ khi engine.want_frames. frame = dict(side, front, Ls, Lf, side_idx, vis_side, vis_front); ảnh BGR đã copy."""

    def on_ruler(self, status): pass

    def on_state(self, state):
        """dict(state, calibrating, calibLeft, sittingSec, distanceCm, neck, tilt, distance, away). ~4 lần/giây + khi đổi."""

    def on_alert(self, ev):
        """Sự kiện ALERT_* / REMINDER (đã có notify) – cùng dict với dòng events.jsonl."""

    def on_metrics(self, metric):
        """Bản metrics mỗi 60 giây."""

    def on_sync(self, info):
        """dict(sent, pending, dead, online, text, lastError). ~1 lần/giây."""

    def on_config(self, changed):
        """Cấu hình mới vừa áp dụng (tập khoá đã đổi)."""

    def on_finished(self, reason, stats):
        """reason: quit | video_end | camera_lost | max_sec | stopped | error. stats = thống kê outbox."""

    def on_survey(self, session_id):
        """Đến lúc hiện thẻ hỏi phút 120 (chỉ khi tham gia nghiên cứu). Trả lời qua engine.answer_survey()."""

    def on_survey_hide(self):
        """Thẻ hỏi hết hạn / phiên kết thúc: ẩn thẻ."""

    def on_error(self, message):
        """Không khởi động được hoặc vòng lặp gặp lỗi."""


@dataclass
class EngineOptions:
    side: str = "1"
    front: str = "0"
    side_video: str = None
    front_video: str = None
    config: str = os.path.join(APP_DIR, "app_config.json")
    events: str = os.path.join(APP_DIR, "out", "events.jsonl")
    metrics_out: str = os.path.join(APP_DIR, "out", "metrics.jsonl")
    outbox: str = os.path.join(APP_DIR, "out", "outbox.db")
    log: str = None
    no_face: bool = False
    max_sec: float = None
    stream_camera: str = None
    stream_rtsp_base: str = "rtsp://127.0.0.1:8554"
    ffmpeg: str = "ffmpeg"
    distance_profiles: object = None
    distance_choice: str = None
    workspace_id: str = None
    workspace_name: str = 'Chưa gán vị trí'
    workspace_db: str = None
    setup_context: object = None
    render_legacy: bool = False        # vẽ vis_side/vis_front kiểu OpenCV cũ (CLI); Qt tự vẽ nên để False
    research_db: str = None            # CSDL chế độ nghiên cứu theo (máy chủ, tài khoản); None = không dùng
    send: bool = True                  # False = chế độ không đăng nhập: chỉ nhắc tại chỗ, không ghi outbox, không gửi


class _LocalOutbox:
    """Thay Outbox khi EngineOptions.send = False: không ghi gì xuống đĩa."""

    def stats(self):
        return dict(sent=0, pending=0, dead=0)

    def close(self):
        pass


class _LocalSender:
    """Thay Sender khi EngineOptions.send = False (không đăng nhập): không xếp hàng, không gửi."""
    base_url = None
    online = None
    last_error = None

    def enqueue_event(self, ev): pass
    def enqueue_metric(self, m): pass
    def enqueue_survey(self, item_id, payload): pass
    def configure(self, *a, **k): pass
    def start(self): pass
    def stop(self, timeout=None): pass
    def status_text(self): return "chua dang nhap, khong gui"


def load_config(path):
    """(AppConfig, model_cfg) – dùng khi cần biết api_base_url trước khi tạo engine."""
    model_cfg = json.load(open(os.path.join(HERE, "posture_config.json"), encoding="utf-8"))
    return AppConfig(path, model_cfg), model_cfg


def draw_distance(frame, cm, status):
    if frame is None:
        return
    txt = f"cach man hinh {cm:.0f} cm" if np.isfinite(cm) else "cach man hinh: --"
    col = {"CANH BAO": (0, 0, 255), "BAD": (0, 165, 255)}.get(status, (255, 255, 255))
    cv2.rectangle(frame, (0, 90), (frame.shape[1], 130), (30, 30, 30), -1)
    cv2.putText(frame, txt, (15, 120), 0, 0.8, col, 2)


def apply_config(cfg, trackers, rem, pres):
    for t in trackers:
        t.configure(alert_sec=cfg["alert_sec"], clear_sec=cfg["clear_sec"],
                    repeat_sec=cfg["repeat_sec"], cooldown_sec=cfg["cooldown_sec"])
    rem.configure(sit_limit_min=cfg["sit_limit_min"], sit_repeat_min=cfg["sit_repeat_min"],
                  eye_break_min=cfg["eye_break_min"])
    pres.away_sec = cfg["away_sec"]


class PostureEngine:
    CAMERA_LOSS_SEC = 3.0       # ponytail: phát hiện giữa các read(); driver treo cần capture process riêng.
    UI_ONLY_SNAP = ("postureClass", "postureProbs")
    STATE_EVERY = 0.25          # giây giữa hai lần phát on_state
    CALIB_RETRY_SEC = 3.0       # hiệu chỉnh không đạt: hiện lý do bấy nhiêu giây rồi tự làm lại
    MOTION_WIN_SEC = 10.0       # cửa sổ tính độ lệch chuẩn vai (Estrada 2023: cửa sổ 10 s)
    MOTION_MIN_SAMPLES = 20     # ít hơn thế thì chưa đủ để kết luận đang cử động
    # RULA (McAtamney & Corlett 1993), điểm cổ: gập 0–10° = 1 điểm, > 10° = 2 điểm. Ở đây dùng góc cổ SO VỚI BASELINE lúc
    # hiệu chỉnh (không phải góc tuyệt đối như RULA), nên chỉ là xấp xỉ: vượt mức này = đang cúi đầu, không tính là nhún vai.
    SHRUG_NECK_GUARD_DEG = 10.0
    SYNC_EVERY = 1.0            # giây giữa hai lần đọc trạng thái gửi (SQLite)

    def __init__(self, opts, cfg=None, model_cfg=None, auth=None, config_sync=None, notifier=None,
                 listener=None, viewer=None, iot=None):
        self.o = opts
        if cfg is None:
            cfg, model_cfg = load_config(opts.config)
        self.cfg, self.model_cfg = cfg, model_cfg or {}
        self.auth, self.config_sync = auth, config_sync
        self.notifier = notifier if notifier is not None else Notifier(cfg)
        self.listener = listener or EngineListener()
        self.iot = iot                # IotNotifier (gửi cảnh báo xuống ESP32) hoặc None
        self.viewer = viewer          # CLI: viewer.show(engine, vis_side, vis_front) -> mã phím hoặc -1
        self.want_frames = False
        self._stop = threading.Event()
        self._recalib = threading.Event()
        self._skip_front = threading.Event()
        self._front_off = False
        self._thread = None
        self.finish_reason = None
        # điền ở _setup()
        self.elog = self.snap = self.sender = self.outbox = self.agg = self.rem = self.pres = None
        self.last_metric = None
        self._applied_config = (None, None)
        self.now = 0.0
        self.sync_info = {}
        self.streams = {}
        self.stream_error = None
        self._organization_stream = False
        self._stream_requests = queue.SimpleQueue()
        self._ruler_requests = queue.SimpleQueue()
        self.ruler = None
        self._shoulder_variant = "tilt"

    # ---------------------------------------------------------------- điều khiển
    def user_id(self):
        return self.auth.user_id if self.auth else self.cfg["user_id"]

    def start(self):
        """Chạy trong luồng riêng. Lỗi khởi động báo qua listener.on_error."""
        self._thread = threading.Thread(target=self.run_guarded, name="PostureEngine", daemon=True)
        self._thread.start()

    def run_guarded(self):
        """Như run() nhưng không ném lỗi: báo qua listener.on_error/on_finished (dùng cho luồng nền, QThread)."""
        try:
            self.run()
        except EngineError as e:
            self.finish_reason = "error"
            self.listener.on_error(str(e))
            self.listener.on_finished("error", {})
        except Exception as e:                     # không để luồng chết im lặng
            self.finish_reason = "error"
            self.listener.on_error(f"Lỗi không mong muốn: {e}")
            self.listener.on_finished("error", {})

    def stop(self):
        self._stop.set()

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def request_distance_ruler(self, action, value=None):
        self._ruler_requests.put((action, value))

    def request_recalibrate(self):
        """Hiệu chỉnh lại từ đầu (cũng bật lại camera laptop nếu trước đó đã bỏ qua)."""
        self._recalib.set()

    def request_skip_front(self):
        """Bỏ qua camera laptop: chạy không đo lệch vai và khoảng cách (khi camera laptop không thấy đủ hai vai)."""
        self._skip_front.set()

    def request_stream(self, camera, ffmpeg=None, organization=False, rtsp_base=None):
        """Chỉ lệnh từ người dùng; vòng lặp camera sở hữu vòng đời publisher."""
        if camera not in (None, "side", "front", "both"):
            raise ValueError("Camera không hợp lệ.")
        self._stream_requests.put((camera, ffmpeg or self.o.ffmpeg, organization, rtsp_base or self.o.stream_rtsp_base))

    def _update_stream(self):
        request = None
        while not self._stream_requests.empty():
            request = self._stream_requests.get_nowait()
        if request is None:
            return
        camera, ffmpeg, organization, rtsp_base = request
        for publisher in self.streams.values():
            publisher.stop(wait=False)
        self.streams.clear()
        self.stream_error = None
        self._organization_stream = organization
        if camera is None:
            return
        if not self.o.send or not (self.auth or self.cfg["api_token"]):
            self.stream_error = "Đăng nhập để chia sẻ camera trên web."
            return
        if organization and not getattr(self.auth, "org_id", None):
            self.stream_error = "Tài khoản chưa thuộc tổ chức để chia sẻ camera."
            return
        cameras = ("side", "front") if camera == "both" else (camera,)
        if "front" in cameras and (self.cap_f is None or self._front_off):
            self.stream_error = "Camera trước chưa hoạt động. Chọn camera hông hoặc hiệu chỉnh lại camera trước."
            return

        def credentials():
            if self.auth:
                return self.auth.credentials(self.cfg["api_base_url"])
            return self.cfg["api_base_url"], self.cfg["api_token"]

        scope = {"organization": True} if organization else {}
        try:
            for angle in cameras:
                publisher = LivePublisher(credentials, self.elog.device_id, angle, rtsp_base,
                                          ffmpeg, auth=self.auth, **scope)
                self.streams[angle] = publisher
                publisher.start()
        except (OSError, ValueError, RuntimeError):
            for publisher in self.streams.values():
                publisher.stop(wait=False)
            self.streams.clear()
            self.stream_error = "Không bật được chia sẻ. Kiểm tra công cụ truyền hình và kết nối máy chủ rồi thử lại."

    def _submit_stream_frames(self, side_frame, front_frame):
        if self._front_off and "front" in self.streams:
            self.streams.pop("front").stop(wait=False)
            self.stream_error = "Đã dừng chia sẻ vì camera trước đã được bỏ qua."
        for angle, publisher in self.streams.items():
            publisher.submit(side_frame if angle == "side" else front_frame)

    def stream_info(self):
        return dict(states={angle: publisher.state for angle, publisher in self.streams.items()},
                    error=self.stream_error,
                    organizationSharing=bool(self.streams) and self._organization_stream,
                    organizationAvailable=bool(getattr(self.auth, "org_id", None)),
                    deviceId=self.elog.device_id if getattr(self, 'elog', None) else None,
                    frontAvailable=self.cap_f is not None and not self._front_off)

    @property
    def front_skipped(self):
        return self._front_off

    def sitting_sec(self):
        return self.rem.sitting_sec(self.now) if self.rem else 0.0

    @property
    def away(self):
        return bool(self.pres and self.pres.away)

    # ---------------------------------------------------------------- khởi tạo
    def _open_cam(self, v):
        v = int(v) if str(v).lstrip("-").isdigit() else v
        if isinstance(v, str):
            c = cv2.VideoCapture(v)
            c.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            return c
        for api in (cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY):
            c = cv2.VideoCapture(v, api)
            if c.isOpened():
                for _ in range(15):
                    ok, fr = c.read()
                    if ok and fr is not None:
                        return c
                    time.sleep(0.1)
            c.release()
        return cv2.VideoCapture(v)

    def _cam_profile(self):
        """{'side': CamConfig, 'front': CamConfig} từ recording/cam_profile.json (kết quả --check-cams); {} nếu chưa có."""
        try:
            from recording.check_cams import load_profile
            return load_profile()
        except Exception:                                    # thiếu gói recording hoặc file hỏng: dùng cách mở cũ
            return {}

    def _open_role(self, v, role):
        """Mở camera theo profile của máy (backend/MJPG/cỡ hình) nếu có; không có hoặc mở lỗi thì quay về _open_cam."""
        cfg = self._cam_profile().get(role)
        if cfg is not None and str(v).lstrip("-").isdigit():
            from recording.capture import open_camera
            c = open_camera(int(v), cfg)
            if c.isOpened():
                return c
            c.release()
        return self._open_cam(v)

    def _setup(self):
        o, cfg = self.o, self.cfg
        self.sess = ort.InferenceSession(os.path.join(HERE, "posture_transformer.onnx"),
                                         providers=["CPUExecutionProvider"])
        self.WIN, self.FPS = self.model_cfg["window"], self.model_cfg["fps"]
        self.posture_idx = posture_class.find_posture_output(o_.name for o_ in self.sess.get_outputs())  # None = model cũ 1 output
        self.posture_classes = list(self.model_cfg.get("classes") or [])
        task = os.path.join(HERE, "pose_landmarker_full.task")

        self.use_video = o.side_video is not None
        is_off = lambda v: (int(v) if str(v).lstrip("-").isdigit() else v) == -1
        self.cap_s = cv2.VideoCapture(o.side_video) if self.use_video else self._open_role(o.side, "side")
        if not self.cap_s.isOpened():
            raise EngineError("Không mở được camera hông. Kiểm tra dây cắm, quyền camera và đóng ứng dụng đang dùng camera.")
        self.cap_f = None
        camera_before = None
        if o.front_video or (not self.use_video and not is_off(o.front)):
            if o.distance_profiles is not None and not o.front_video:
                camera_before = capture_identity(o.front)
            self.cap_f = cv2.VideoCapture(o.front_video) if o.front_video else self._open_role(o.front, "front")
            if not self.cap_f.isOpened():
                raise EngineError("Không mở được camera trước. Kiểm tra kết nối, quyền camera hoặc tắt camera trước trong thiết lập.")
        self.det_s = PoseDetector(task)
        self.det_f = PoseDetector(task) if self.cap_f is not None else None
        self.ed = None
        if self.cap_f is not None:
            self.ed = EyeDistance(os.path.join(HERE, "face_landmarker.task"), cfg["camera_hfov_deg"],
                                  use_face=not o.no_face)
            self.ed.focal = cfg["camera_focal_px"]
            if o.distance_profiles is not None:
                backend = capture_backend(self.cap_f)
                identity = verified_camera(camera_before, capture_identity(o.front) if camera_before else None, backend)
                self.ruler = DistanceRuler(self.ed, o.distance_profiles, identity, backend,
                                           default=o.distance_choice == "default")
                if o.distance_choice == "ruler":
                    self.ruler.command("open")
        self.vid_fps = self.cap_s.get(cv2.CAP_PROP_FPS) or 30

        # cảnh báo + sự kiện
        self.tr_neck, self.tr_tilt, self.tr_dist = (AlertTracker("NECK_TRUNK"), AlertTracker("SHOULDER_TILT"),
                                                    AlertTracker("TOO_CLOSE"))
        self.trackers = (self.tr_neck, self.tr_tilt, self.tr_dist)
        self.pres, self.rem = PresenceTracker(), Reminders()
        apply_config(cfg, self.trackers, self.rem, self.pres)
        self.elog = EventLog(o.events, self.model_cfg.get("version"), wall_t0=time.time(), user_id=self.user_id(),
                             listeners=[self._notify_local, self._relay_alert])
        if self.auth is not None and o.workspace_db:
            self.elog.listeners.append(self._save_profile_calibration)
        if self.iot is not None:
            self.elog.listeners.append(self._relay_iot_event)

        # gửi dữ liệu
        if o.send:
            self.outbox = Outbox(o.outbox)
            self.sender = Sender(self.outbox, cfg["api_base_url"], cfg["api_token"], self.elog.device_id,
                                 interval=cfg["batch_interval_sec"], batch_max=cfg["batch_max"], auth=self.auth)
        else:
            self.outbox, self.sender = _LocalOutbox(), _LocalSender()
        os.makedirs(os.path.dirname(os.path.abspath(o.metrics_out)), exist_ok=True)
        self.metrics_f = open(o.metrics_out, "a", encoding="utf-8")
        self.agg = MetricsAggregator(self._on_metric, self.elog.wall_t0, self.elog.session_id, self.elog.device_id,
                                     self.user_id(), window_sec=cfg["metrics_window_sec"],
                                     model_version=self.model_cfg.get("version"), app_version=EventLog.APP_VERSION)
        self.elog.listeners += [self.sender.enqueue_event, self.agg.on_event]
        self.survey = self._make_survey(o)
        self.sender.start()
        self.elog.emit(dict(eventType="SESSION_START", t=0.0, frontCam=self.cap_f is not None,
                            distanceMethod=None if self.ed is None else ("iris" if self.ed.det else "ipd")),
                       config=cfg.snapshot())
        self.snap = dict(pBad=None, neck=None, trunk=None, headPitch=None, rulaB=None, tiltRel=None, raiseRel=None, distanceCm=None,
                         postureClass=None, postureProbs=None)
        self.logf = open(o.log, "w", encoding="utf-8") if o.log else None
        if self.logf:
            self.logf.write("time,posture,p_bad," + ",".join(FEATURES)
                            + ",rula_b,shoulder,tilt_rel,raise_rel,distance_cm,distance\n")

        if o.stream_camera:
            self.request_stream(o.stream_camera)
        if self.config_sync:
            self.config_sync.start()

    def _make_survey(self, o):
        """Thẻ hỏi phút 120: chỉ khi đăng nhập, có CSDL nghiên cứu và người dùng đã bật. Lỗi thì bỏ qua, không chặn phiên."""
        self.research_store = None
        if not (o.send and self.auth is not None and o.research_db):
            return None
        try:
            from research import ResearchStore, SurveyScheduler
            self.research_store = ResearchStore(o.research_db)
            sch = SurveyScheduler(self.research_store, self.auth.user_id, self.elog.session_id,
                                  emit=lambda i, p: self.sender.enqueue_survey(i, p),
                                  show=self.listener.on_survey, hide=self.listener.on_survey_hide,
                                  device_id=self.elog.device_id, started_wall=self.elog.wall_t0,
                                  camera_setup="side90+laptop" if self.cap_f is not None else "side90")
            return sch if sch.begin() == "invited" else None
        except Exception as e:
            print("Chế độ nghiên cứu không chạy được, bỏ qua:", e)
            return None

    def answer_survey(self, value):
        """Từ giao diện (luồng khác). value: none|neck|lower_back|both|skip. True nếu được ghi nhận."""
        sch = getattr(self, "survey", None)
        return bool(sch and sch.answer(value))

    def _reload_config(self, now, boundary):
        cfg, agg = self.cfg, self.agg
        changed = cfg.reload()
        if self.config_sync and hasattr(self.config_sync, "take_policy") and hasattr(self.notifier, "policy"):
            policy = self.config_sync.take_policy()
            if policy is not None:
                try:
                    self.notifier.policy.apply(policy)
                except ValueError:
                    print("Chính sách nhắc không hợp lệ; giữ bản đang dùng")
        remote = self.config_sync.take() if self.config_sync else None
        remote_ok = False
        if remote is not None:
            try:
                changed |= cfg.apply_remote(remote)
                remote_ok = True
            except ValueError:
                print("Cấu hình máy chủ không hợp lệ; giữ cấu hình đang dùng")

        if changed:
            apply_config(cfg, self.trackers, self.rem, self.pres)
            if "camera_focal_px" in changed and self.ed is not None:
                self.ed.focal = cfg["camera_focal_px"]
                self.ed.focal_kind = None
        applied = self._applied_config
        if remote is not None and hasattr(self.config_sync, "complete"):
            metadata = self.config_sync.complete(remote_ok)
            if remote_ok and metadata is not None:
                applied = (metadata["version"], metadata["revision"])
        if applied != self._applied_config or "metrics_window_sec" in changed:
            agg.split_at(boundary, applied[0], int(cfg["metrics_window_sec"]))
            self._applied_config = applied
        if changed:
            self.elog.user_id = agg.user_id = self.user_id()
            if changed & {"api_base_url", "api_token", "batch_interval_sec", "batch_max"}:
                self.sender.configure(cfg["api_base_url"], cfg["api_token"], cfg["batch_interval_sec"], cfg["batch_max"])
            self.elog.emit(dict(eventType="CONFIG_APPLIED", t=now, changedKeys=sorted(changed)), config=cfg.snapshot())
            print("Đã áp dụng cấu hình mới:", sorted(changed))
            self.listener.on_config(set(changed))
            if self.iot is not None:
                self.iot.on_config(set(changed), cfg)

    def _on_metric(self, m):
        self.last_metric = m
        self.metrics_f.write(json.dumps(m, ensure_ascii=False) + "\n")
        self.metrics_f.flush()
        self.sender.enqueue_metric(m)
        self.listener.on_metrics(m)

    def _save_profile_calibration(self, event):
        if event.get('eventType') == 'CALIBRATED':
            from workspace_profiles import WorkspaceProfiles
            WorkspaceProfiles(self.o.workspace_db).save_calibration(self.auth, self.elog.device_id, self.o.workspace_id, event)
            if self.o.setup_context is not None and not self._front_off:
                from workspace_setup import WorkspaceSetup, now
                WorkspaceSetup(self.o.workspace_db).confirm(self.o.setup_context, 'CALIBRATION', now())

    def _reminder_state(self, tracker):
        details = {"number": tracker.reminder_number}
        if tracker.alert_type == "NECK_TRUNK":
            details.update(postureClass=tracker.current_label, changed=tracker.label_changed)
        elif tracker.alert_type == "SHOULDER_TILT":
            details["variant"] = self._shoulder_variant
        return details

    def _notify_local(self, event):
        # Giữ ngữ cảnh hiển thị trên máy, bên ngoài sự kiện đã chuẩn hóa để gửi máy chủ.
        if event.get("notify"):
            tracker = next((t for t in self.trackers if t.alert_type == event.get("alertType")), None)
            if tracker is not None:
                event = dict(event, postureReminder=self._reminder_state(tracker))
        self.notifier(event)

    def _relay_alert(self, ev):
        if ev.get("notify"):
            self.listener.on_alert(ev)

    def _relay_iot_event(self, ev):
        self.iot.on_event(ev, posture_class=(self.snap or {}).get("postureClass"))

    def _emit(self, events):
        if events:
            # postureClass/postureProbs chỉ cho UI; chưa đưa vào payload gửi backend (chờ chốt với Tân)
            snap = {k: v for k, v in self.snap.items() if k not in self.UI_ONLY_SNAP}
            self.elog.emit_all(events, snapshot=snap, config=self.cfg.snapshot())

    def _start_calib(self, now=None):
        evs = []
        for t in self.trackers:
            evs += t.reset(now, "RECALIBRATE")
        self._emit(evs)
        return calibration.new_samples()

    # ---------------------------------------------------------------- phát trạng thái
    def _posture_state(self, calibrating):
        if calibrating:
            return STATE_CALIBRATING
        if self.pres.away:
            return STATE_AWAY
        if not getattr(self, '_neck_observed', False):
            return 'UNKNOWN'
        if any(t.status in ("BAD", "CANH BAO") for t in self.trackers):
            return STATE_BAD
        return STATE_GOOD

    def _posture_class_for(self, state, snap):
        """Lớp tư thế cho UI: chỉ khi trạng thái tổng GOOD/BAD; BAD do lệch vai/khoảng cách (cổ vẫn tốt) thì không có lớp."""
        if self.posture_idx is None:
            return None                       # model cũ 1 output
        if state == STATE_GOOD:
            return "GOOD"
        pc = snap.get("postureClass")
        return pc if state == STATE_BAD and pc != "GOOD" else None

    def _metric_posture_class(self, neck_status, snap):
        """Lớp để cộng dồn vào metrics: theo tracker cổ (đã median + debounce), không phụ thuộc lệch vai/khoảng cách.
        None khi model cũ (1 output) hoặc cổ chưa có trạng thái rõ."""
        if self.posture_idx is None:
            return None
        if neck_status == "GOOD":
            return "GOOD"
        if neck_status in ("BAD", "CANH BAO"):
            pc = snap.get("postureClass")
            return pc if pc and pc != "GOOD" else None
        return None

    def _observe(self, state):
        if self.config_sync and hasattr(self.config_sync, 'observations'):
            self.config_sync.observations.put(self.elog.device_id, self.elog.session_id, state)

    def _publish_sync(self):
        st = self.outbox.stats()
        self.sync_info = dict(sent=st.get("sent", 0), pending=st.get("pending", 0), dead=st.get("dead", 0),
                              online=self.sender.online if self.sender.base_url else None,
                              hasServer=bool(self.sender.base_url), text=self.sender.status_text(),
                              lastError=self.sender.last_error,
                              storageError=getattr(self.sender, 'storage_error', None),
                              authLost=bool(self.auth is not None and self.auth.lost),
                              lostKind=self.auth.lost_kind if self.auth is not None else None)
        self.sync_info['configStatus'] = self.config_sync.status() if self.config_sync and hasattr(self.config_sync, 'status') else None
        if self.config_sync and hasattr(self.config_sync, 'observations') and hasattr(self.sender, 'diagnostics'):
            config_ms = (self.sync_info['configStatus'] or {}).get('fetchApplyMs')
            self.config_sync.observations.set_diagnostics(self.sender.diagnostics(config_ms=config_ms))
        if self.auth is not None and self.o.workspace_db:
            self.sync_info['workspaceStatus'] = f'Vị trí đang dùng: {self.o.workspace_name}.'
            remote_workspace = getattr(self.config_sync, 'workspace_current', None) if self.config_sync else None
            if remote_workspace is not None:
                device = remote_workspace.get('device')
                workspace = remote_workspace.get('workspace')
                assigned = device.get('workspaceId') if device else None
                inactive = device and (device.get('status') != 'ACTIVE' or workspace and workspace.get('status') != 'ACTIVE')
                if assigned != self.o.workspace_id or inactive:
                    self.sync_info['workspaceStatus'] += ' Hồ sơ trên server đã đổi; mở Vị trí làm việc để xác nhận và hiệu chỉnh lại.'
            if self.config_sync and getattr(self.config_sync, 'workspace_error', False):
                self.sync_info['workspaceStatus'] += ' Chưa kiểm tra được hồ sơ trên server.'
        if self.sync_info['hasServer'] and hasattr(self.notifier, 'policy'):
            self.sync_info['notificationStatus'] = self.notifier.policy.status()
            if self.config_sync and getattr(self.config_sync, 'policy_error', False):
                self.sync_info['notificationStatus'] += ' Chưa lấy được chính sách mới.'
            elif self.config_sync and getattr(self.config_sync, 'policy_legacy', False):
                self.sync_info['notificationStatus'] += ' Backend cũ chưa hỗ trợ chính sách nhắc.'
        self.listener.on_sync(self.sync_info)

    def _calib_payload(self, progress, cal_fail, now, front_available):
        """Danh sách kiểm tra hiệu chỉnh cho giao diện: checks [{code,label,ok,message}], lý do khi không đạt, đếm ngược làm lại."""
        checks = [dict(code=c["code"], label=c["label"], ok=c["ok"], message=c["message"])
                  for c in (progress["checks"] if progress else [])]
        return dict(stage="failed" if cal_fail else "measuring", checks=checks,
                    reasons=list(cal_fail["reasons"]) if cal_fail else [],
                    retryLeft=max(cal_fail["until"] - now, 0.0) if cal_fail else 0.0,
                    frontAvailable=front_available, frontSkipped=not front_available or self._front_off, seconds=self.cfg["calib_sec"])

    # ---------------------------------------------------------------- chạy
    def run(self):
        """Chạy tới khi hết video / người dùng thoát / stop(). Trả về lý do kết thúc."""
        try:
            self._setup()
        except BaseException:
            for c in (getattr(self, "cap_s", None), getattr(self, "cap_f", None)):
                if c is not None:
                    c.release()
            raise
        reason = "stopped"
        try:
            reason = self._loop()
        except Exception as e:
            reason = "error"
            print("Engine lỗi:", e)
            self.listener.on_error(f"Lỗi khi xử lý: {e}")
        finally:
            self._observe('CAMERA_LOST' if reason == 'camera_lost' else 'OFFLINE')
            stats = self._shutdown()
        self.finish_reason = reason
        self.listener.on_finished(reason, stats)
        return reason

    def _loop(self):
        o, cfg = self.o, self.cfg
        cap_s, cap_f, det_s, det_f, ed = self.cap_s, self.cap_f, self.det_s, self.det_f, self.ed
        trackers, tr_neck, tr_tilt, tr_dist = self.trackers, self.tr_neck, self.tr_tilt, self.tr_dist
        pres, rem, agg, snap, emit = self.pres, self.rem, self.agg, self.snap, self._emit
        WIN, FPS, sess = self.WIN, self.FPS, self.sess
        use_video, vid_fps = self.use_video, self.vid_fps
        render = o.render_legacy or self.viewer is not None

        cal, side, f, base, tilt_base = self._start_calib(), None, None, None, None
        raise_base = None                                     # baseline độ nâng vai (shoulder_raise)
        cal_fail, progress, last_prog = None, None, -1e9       # hiệu chỉnh không đạt: chờ vài giây rồi làm lại
        buf = collections.deque(maxlen=WIN)
        valid_buf = collections.deque(maxlen=WIN)
        p_hist, t_hist, d_hist = (collections.deque(maxlen=5) for _ in range(3))     # median filter 5 kết quả
        pc_hist = collections.deque(maxlen=5)                # xác suất 6 lớp, cùng độ dài p_hist
        r_hist = collections.deque(maxlen=5)                                         # median filter độ nâng vai
        mot_hist = collections.deque()                       # (t, tiltRel, raiseRel) thô trong ~10 s: đo cử động (Estrada 2023)
        p_med, t_med, d_med, ang, rula_lab = 0.0, np.nan, np.nan, None, None
        r_med = np.nan
        last_s = last_f = last_cfg = -1e9
        Ls_draw = Lf_draw = None
        frame_i, t_start, now = 0, time.monotonic(), 0.0
        side_missing = front_missing = None
        last_distance_kind = None
        was_ruler_active = False
        guard_s, guard_f = FrozenFrameGuard(), FrozenFrameGuard()   # khung trùng y hệt ≥ 2 giây = mất tín hiệu
        last_state_t = last_sync_t = -1e9
        last_state = last_stage = None
        self._neck_observed = False

        while not self._stop.is_set():
            self._update_stream()
            ok, fs = cap_s.read()
            if not ok or fs is None:
                if use_video:
                    return "video_end"
                if side_missing is None:
                    side_missing = time.monotonic()
                    self._neck_observed = False
                    tr_neck.observe_label(None)
                    buf.clear(); valid_buf.clear()
                    self._observe('UNKNOWN')
                    self.listener.on_state(dict(state='UNKNOWN', stream=self.stream_info()))
                if time.monotonic() - side_missing >= self.CAMERA_LOSS_SEC:
                    self.listener.on_error("Mất hình camera hông. Cắm lại camera, kiểm tra quyền camera và đóng ứng dụng đang dùng camera.")
                    return "camera_lost"
                time.sleep(0.03)
                continue
            side_missing = None
            ff = None
            if cap_f is not None:
                okf, ff = cap_f.read()
                if not okf or self._front_off:
                    ff = None
                if not use_video and not self._front_off and ff is None:
                    if front_missing is None:
                        front_missing = time.monotonic()
                        self._observe('UNKNOWN')
                        self.listener.on_state(dict(state='UNKNOWN', stream=self.stream_info()))
                    if time.monotonic() - front_missing >= self.CAMERA_LOSS_SEC:
                        self.listener.on_error("Mất hình camera trước. Cắm lại camera hoặc tắt camera trước trong thiết lập.")
                        return "camera_lost"
                else:
                    front_missing = None
            frame_i += 1
            self._submit_stream_frames(fs, ff)
            now = self.now = (frame_i / vid_fps) if use_video else (time.monotonic() - t_start)
            if o.max_sec and now > o.max_sec:
                return "max_sec"
            ts = int(now * 1000)
            sample_s = now - last_s >= 1.0 / FPS
            sample_f = ff is not None and now - last_f >= 1.0 / FPS
            Ls, Ws = det_s(fs, ts) if sample_s else (None, None)
            Lf = det_f(ff, ts)[0] if sample_f else None
            dpx, dkind = (ed.measure(ff, ts, Lf) if (sample_f and ed is not None) else (np.nan, None))
            if sample_s:
                last_s, Ls_draw = now, Ls
            if sample_f:
                last_f, Lf_draw = now, Lf
            raw = None
            vis_s = vis_f = None
            if self.want_frames:      # ảnh sạch (chưa vẽ) để giao diện tự vẽ khung xương
                raw = dict(side=fs.copy(), front=None if ff is None else ff.copy(), Ls=Ls_draw, Lf=Lf_draw)

            # Apply on the first frame crossing a whole-second boundary so adjacent metrics share the cut.
            config_second = math.floor(agg.wall_t0 + now)
            if config_second - last_cfg >= 2:
                last_cfg = config_second
                self._reload_config(now, config_second)

            ruler_active = False
            if self.ruler is not None:
                changed = False
                if sample_f:
                    changed = self.ruler.on_geometry(ff, cap_f.get(cv2.CAP_PROP_FOURCC), cap_f.get(cv2.CAP_PROP_ZOOM))
                while not self._ruler_requests.empty():
                    action, value = self._ruler_requests.get_nowait()
                    changed = self.ruler.command(action, value) or changed
                if sample_f:
                    self.ruler.sample(now, dpx, dkind, ff.shape[1])
                status = self.ruler.status(now)
                if status is not None and status["phase"] is not None:
                    self.listener.on_ruler(status)
                ruler_active = self.ruler.phase in ("ready", "collecting", "failed", "result")
                if changed:
                    d_hist.clear()
                    d_med, last_distance_kind = np.nan, None
                    snap["distanceCm"] = None
                    emit(tr_dist.reset(now, "RECALIBRATE"))
                    if base is None:
                        cal, cal_fail, progress, last_prog = self._start_calib(), None, None, -1e9
            calibrating = base is None
            if calibrating and was_ruler_active and not ruler_active:
                cal, cal_fail, progress, last_prog = calibration.new_samples(), None, None, -1e9
            was_ruler_active = ruler_active
            left = cfg["calib_sec"] if calibrating else 0.0
            if calibrating and not ruler_active:  # =================== hiệu chỉnh tư thế
                front_on = cap_f is not None and not self._front_off
                if cal_fail is not None:                 # vừa không đạt: hiện lý do vài giây rồi làm lại
                    left = 0.0
                    if now >= cal_fail["until"]:
                        cal, cal_fail, progress, last_prog = self._start_calib(), None, None, -1e9
                        left = float(cfg["calib_sec"])        # lượt mới bắt đầu từ khung sau
                else:
                    if cal["t0"] is None:
                        cal["t0"] = now
                    if sample_s:
                        self._neck_observed = False
                        cal["n_s"] += 1
                        if float(fs.mean()) < calibration.DARK_MEAN:
                            cal["dark_s"] = cal.get("dark_s", 0) + 1
                    if sample_f:
                        cal["n_f"] += 1
                    if Ls is not None:
                        cal["L"].append(Ls)
                        cal["W"].append(Ws)
                    if Lf is not None:
                        cal["tilt"].append(shoulder_tilt(Lf))
                        cal.setdefault("raise", []).append(shoulder_raise(Lf))
                    if dkind:
                        cal["dpx"].append(dpx)
                        cal["dkind"].append(dkind)
                    left = cfg["calib_sec"] - (now - cal["t0"])
                    width = ff.shape[1] if ff is not None else 640
                    if left > 0 and now - last_prog >= 0.5:      # danh sách kiểm tra cập nhật trực tiếp
                        last_prog = now
                        progress = calibration.evaluate(cal, cfg, front_on, ed, width, final=False)
                if cal_fail is None and left <= 0:
                    res = calibration.evaluate(cal, cfg, front_on, ed, width, final=True)
                    if not res["ok"]:
                        # KHÔNG lưu baseline: tư thế chưa chuẩn không được lấy làm mốc. Ghi sự kiện (chỉ ở máy), tự làm lại.
                        progress = cal_fail = dict(res, until=now + self.CALIB_RETRY_SEC)
                        print("Hiệu chỉnh không đạt, sẽ làm lại sau", self.CALIB_RETRY_SEC, "giây:")
                        for r in res["reasons"]:
                            print(f"  - [{r['code']}] {r['message']}")
                        print("  Số đo và ngưỡng từng mục:")
                        for line in calibration.describe(res):
                            print("   ", line)
                        self.elog.emit(dict(eventType="CALIBRATION_FAILED", t=now, reasons=res["reasons"],
                                            checks={c["code"]: c["ok"] for c in res["checks"]},
                                            details={c["code"]: c["detail"] for c in res["checks"]}))
                        cal_fail["until"] = now + self.CALIB_RETRY_SEC
                    else:
                        for line in calibration.describe(res):
                            print("Kiểm hiệu chỉnh:", line)
                        Lc, Wc = np.stack(cal["L"]), np.stack(cal["W"])
                        side = choose_side(Lc, Wc)
                        f = facing_sign(Lc, side)
                        base = calibration_baseline(sequence_angles(Lc, side, f))
                        tilts = np.array(cal["tilt"], float)
                        tilt_base = float(np.nanmedian(tilts)) if np.isfinite(tilts).sum() >= 5 else None
                        raises = np.array(cal.get("raise", []), float)
                        raise_base = float(np.nanmedian(raises)) if np.isfinite(raises).sum() >= 5 else None
                        if raise_base is not None and raise_base <= 0:
                            raise_base = None                       # tai ở dưới vai = bắt sai điểm khớp
                        dist_base = np.nan
                        if ed is not None:
                            known_cm = cfg["calib_distance_cm"] if self.ruler is None else None
                            med_px = ed.calibrate(cal["dpx"], cal["dkind"], known_cm)
                            if med_px is not None:
                                dist_base = ed.to_cm(med_px, ed.kind, ff.shape[1] if ff is not None else 640)
                        self.elog.emit(dict(eventType="CALIBRATED", t=now, side="left" if side == 0 else "right",
                                            baseline={"neck": round(base["neck"], 2), "trunk": round(base["trunk"], 2),
                                                      "headPitch": round(base["head_pitch"], 2)},
                                            shoulderTiltBase=None if tilt_base is None else round(tilt_base, 2),
                                            distanceCm=None if not np.isfinite(dist_base) else round(dist_base, 1),
                                            distanceMethod=None if ed is None else ed.kind,
                                            focalPx=round(ed.focal, 1) if self.ruler is None and ed and ed.focal else None))
                        print(f"Hiệu chỉnh xong: phía {'trái' if side == 0 else 'phải'}, baseline",
                              {k: round(v, 1) for k, v in base.items()},
                              "| lệch vai:", None if tilt_base is None else round(tilt_base, 1),
                              "| nâng vai (tai→vai / rộng vai):", None if raise_base is None else round(raise_base, 3),
                              "| khoảng cách:", None if not np.isfinite(dist_base) else f"{dist_base:.0f} cm")
                        buf.clear(); valid_buf.clear(); p_hist.clear(); pc_hist.clear(); t_hist.clear(); d_hist.clear(); r_hist.clear(); mot_hist.clear()
                        if rem.sit_start is None:
                            rem.start(now)
                lc = max(left, 0)
                if render:
                    vis_s = draw_side(fs, Ls_draw, side, "...", 0, None, None, calib_left=lc)
                    vis_f = draw_front(ff, Lf_draw, "...", None, calib_left=lc) if ff is not None else None

            elif not calibrating:  # ================================= theo dõi
                # ---- có mặt / vắng mặt
                if sample_s or sample_f:
                    present = (Ls is not None) or (Lf is not None) or (dkind is not None)
                    pevs = pres.update(present, now)
                    for e in pevs:
                        if e["eventType"] == "USER_AWAY":
                            for t in trackers:
                                pevs = pevs + t.reset(now, "AWAY")
                            rem.stop()
                            buf.clear(); valid_buf.clear(); p_hist.clear(); pc_hist.clear(); t_hist.clear(); d_hist.clear(); r_hist.clear(); mot_hist.clear()
                        else:
                            rem.start(now)
                    emit(pevs)

                if not pres.away:
                    # ---- nhánh 1: cổ / thân
                    if sample_s:
                        self._neck_observed = False
                        c = None
                        if Ls is not None:
                            c = apply_calibration(sequence_angles(Ls[None], side, f), base)
                            if not angles_ok({k: float(c[0, FEATURES.index(k)]) for k in ANGLE_KEYS}):
                                c = None                  # góc phi lý = bắt sai điểm khớp -> coi như không thấy
                        if c is not None:
                            ang = {k: float(c[0, i]) for i, k in enumerate(FEATURES)}
                            rula_lab, _ = rula_frame_label(c[0])
                            buf.append(to_model_input(c)[0])
                        else:
                            ang = rula_lab = None
                            buf.append(np.zeros(len(FEATURES), np.float32))
                        valid_buf.append(c is not None)
                        if len(buf) == WIN:
                            outs = sess.run(None, {"x": np.stack(buf)[None]})
                            logit = outs[0][0]
                            if self.posture_idx is not None:
                                pc_hist.append(posture_class.softmax(outs[self.posture_idx][0]))
                            p_hist.append(1 / (1 + np.exp(-logit)))
                            p_med = float(np.median(p_hist))
                            thr, hy = cfg["p_bad_threshold"], cfg["p_bad_hysteresis"]
                            bad = True if p_med >= thr + hy else False if p_med <= thr - hy else None
                            self._neck_observed = all(valid_buf) and bad is not None
                            if ang:
                                snap.update(neck=ang["neck"], trunk=ang["trunk"], headPitch=ang["head_pitch"])
                            snap.update(pBad=p_med, rulaB=None if rula_lab is None or not np.isfinite(rula_lab)
                                        else int(rula_lab))
                            neck_events = tr_neck.update(bad, now)
                            mp = posture_class.mean_probs(pc_hist)
                            snap.update(postureProbs=posture_class.probs_dict(mp, self.posture_classes),
                                        postureClass=posture_class.pick_posture_class(
                                            mp, self.posture_classes,
                                            "BAD" if tr_neck.status in ("BAD", "CANH BAO")
                                            else "GOOD" if tr_neck.status == "GOOD" else None))
                            label = snap["postureClass"] if self._neck_observed and bad is True else None
                            tr_neck.observe_label(label, recovering=bad is False)
                            emit(neck_events)

                    # ---- nhánh 2: lệch vai (+ nhún vai khi bật shoulder_raise_on)
                    if sample_f and tilt_base is not None:
                        tv = shoulder_tilt(Lf) if Lf is not None else np.nan
                        raise_on, raise_off = cfg["shoulder_raise_on"], cfg["shoulder_raise_off"]
                        raise_en = raise_on is not None and raise_off is not None and raise_base is not None
                        rv = shoulder_raise(Lf) if raise_en and Lf is not None else np.nan
                        if np.isfinite(tv):
                            t_hist.append(tv - tilt_base)
                        if raise_en and np.isfinite(rv):
                            r_hist.append((raise_base - rv) / raise_base)    # dương = vai nâng lên / gần tai hơn
                        if np.isfinite(tv):                                   # cửa sổ ~10 s để đo cử động
                            mot_hist.append((now, tv - tilt_base,
                                             (raise_base - rv) / raise_base if raise_en and np.isfinite(rv) else np.nan))
                        while mot_hist and now - mot_hist[0][0] > self.MOTION_WIN_SEC:
                            mot_hist.popleft()
                        if t_hist:
                            t_med = float(np.median(t_hist))
                            on, off = cfg["shoulder_tilt_on"], cfg["shoulder_tilt_off"]
                            tilt_bad = abs(t_med) > on
                            bad = True if tilt_bad else False if abs(t_med) < off else None
                            snap["tiltRel"] = t_med
                            if raise_en and r_hist:
                                r_med = float(np.median(r_hist))
                                snap["raiseRel"] = r_med
                                # cúi đầu / đưa đầu ra trước cũng làm tai gần vai: chỉ tính nhún vai khi nhánh cổ/thân ổn
                                neck_ok = (tr_neck.status not in ("BAD", "CANH BAO")
                                           and not (ang and ang["neck"] > self.SHRUG_NECK_GUARD_DEG))
                                r_bad = neck_ok and r_med > raise_on
                                r_good = (not neck_ok) or r_med < raise_off
                                bad = True if (bad is True or r_bad) else False if (bad is False and r_good) else None
                            ok = np.isfinite(tv)
                            # đang cử động (vươn vai, với đồ): độ lệch chuẩn trong 10 s quá lớn -> không báo.
                            # Cả hai ngưỡng null (mặc định) thì bỏ qua hẳn: nhánh vai chạy y như trước PR #22.
                            moving = False
                            m_std, r_std = cfg["shoulder_motion_std"], cfg["shoulder_raise_motion_std"]
                            if ok and (m_std is not None or r_std is not None) and len(mot_hist) >= self.MOTION_MIN_SAMPLES:
                                ts = float(np.std([m[1] for m in mot_hist]))
                                rs = float(np.nanstd([m[2] for m in mot_hist])) if raise_en else np.nan
                                moving = (m_std is not None and ts > m_std) or (
                                    r_std is not None and np.isfinite(rs) and rs > r_std)
                            if moving:
                                tr_tilt.hold_reset()       # chưa CANH BAO: đếm lại alert_sec sau khi hết cử động
                            else:
                                if ok and bad is True:
                                    self._shoulder_variant = "tilt" if tilt_bad else "raised"
                                emit(tr_tilt.update(bad if ok else None, now))

                    # ---- nhánh 3: khoảng cách mắt – màn hình
                    if sample_f and ed is not None:
                        cm = ed.to_cm(dpx, dkind, ff.shape[1])
                        cm_ok = dist_ok(float(cm))        # ngoài 20–150 cm = đo sai, bỏ mẫu
                        if cm_ok:
                            if dkind != last_distance_kind:
                                d_hist.clear()
                                last_distance_kind = dkind
                            d_hist.append(cm)
                        if d_hist:
                            d_med = float(np.median(d_hist))
                            on, off = cfg["distance_on_cm"], cfg["distance_off_cm"]
                            bad = True if d_med < on else False if d_med > off else None
                            snap["distanceCm"] = round(d_med, 1)
                            emit(tr_dist.update(bad if cm_ok else None, now))

                    # ---- nhắc nghỉ
                    emit(rem.update(now))

                if sample_s:                              # cùng mẫu với log.csv -> gộp metrics 60 giây
                    frozen_s = False if use_video else guard_s.update(fs, now)
                    frozen_f = True if ff is None else False if use_video else guard_f.update(ff, now)
                    if frozen_s and frozen_f:
                        pass                              # mọi camera đứng khung: không có mẫu, coveredSec không tăng
                    else:
                        agg.add(now, present=not pres.away and (Ls is not None or Lf is not None),
                                neck_status=None if frozen_s else tr_neck.status,
                                p_bad=p_med if len(buf) == WIN and not frozen_s else None,
                                ang=None if frozen_s else ang,
                                tilt_rel=t_med if tilt_base is not None else None,
                                tilt_status=tr_tilt.status if tilt_base is not None else None,
                                dist_cm=d_med if ed is not None else None,
                                dist_status=tr_dist.status if ed is not None else None,
                                posture_class=None if frozen_s else self._metric_posture_class(tr_neck.status, snap))
                if self.logf and sample_s:
                    self.logf.write(f"{now:.2f},{tr_neck.status},{p_med:.3f},"
                                    + ",".join(f"{ang[k]:.2f}" if ang else "" for k in FEATURES)
                                    + f",{rula_lab},{tr_tilt.status if tilt_base is not None else ''},{t_med:.2f},{r_med:.4f}"
                                    + f",{d_med:.1f},{tr_dist.status if ed is not None else ''}\n")
                if render:
                    vis_s = draw_side(fs, Ls_draw, side, "..." if pres.away else tr_neck.status, p_med, ang, rula_lab)
                    if ff is not None:
                        vis_f = draw_front(ff, Lf_draw, tr_tilt.status if tilt_base is not None and not pres.away
                                           else "...", t_med)
                        draw_distance(vis_f, d_med, tr_dist.status)

            if self.survey is not None:
                self.survey.tick(away=pres.away or calibrating)
            # ------------------------------------------------ phát cho giao diện
            wall = time.time()
            st = 'UNKNOWN' if front_missing else self._posture_state(calibrating)
            stage = None if not calibrating else ("failed" if cal_fail else "measuring")
            if st != last_state or stage != last_stage or wall - last_state_t >= self.STATE_EVERY:
                last_state, last_stage, last_state_t = st, stage, wall
                pcls = self._posture_class_for(st, snap)
                payload = dict(
                    state=st, calibrating=calibrating, calibLeft=max(left, 0) if calibrating else 0.0,
                    sittingSec=rem.sitting_sec(now), away=pres.away,
                    distanceCm=None if not np.isfinite(d_med) or ed is None else float(d_med),
                    neck=tr_neck.status, tilt=tr_tilt.status if tilt_base is not None else "...",
                    distance=tr_dist.status if ed is not None else "...", pBad=snap.get("pBad"),
                    postureClass=pcls, postureLabel=posture_class.class_label_vi(pcls),
                    postureReminders={t.alert_type: self._reminder_state(t) for t in trackers if t.alerting},
                    shoulderVariant=self._shoulder_variant,
                    postureProbs=snap.get("postureProbs") if pcls else None,
                    frontSkipped=cap_f is None or self._front_off, stream=self.stream_info(),
                    calib=self._calib_payload(progress, cal_fail, now, cap_f is not None) if calibrating else None)
                self.listener.on_state(payload)
                self._observe(st)
                if self.iot is not None:
                    self.iot.on_state(payload)
            if wall - last_sync_t >= self.SYNC_EVERY:
                last_sync_t = wall
                self._publish_sync()
            if raw is not None:
                raw.update(side_idx=side, vis_side=vis_s, vis_front=vis_f)
                self.listener.on_frame(raw)
            if self.viewer is not None:
                k = self.viewer.show(self, vis_s, vis_f, frame_i)
                if k == ord("q"):
                    return "quit"
                if k == ord("c"):
                    self._recalib.set()
            if self._skip_front.is_set():          # bỏ qua cam laptop: không đo lệch vai / khoảng cách nữa
                self._skip_front.clear()
                self._front_off = True
                tilt_base, raise_base, t_med, r_med, d_med = None, None, np.nan, np.nan, np.nan
                t_hist.clear(); d_hist.clear(); r_hist.clear(); mot_hist.clear()
                snap.update(tiltRel=None, raiseRel=None, distanceCm=None)
                print("Đã bỏ qua camera laptop: chạy không đo lệch vai và khoảng cách.")
            if self._recalib.is_set():
                self._recalib.clear()
                self._front_off = False
                cal, base, tilt_base, raise_base = self._start_calib(now), None, None, None
                cal_fail, progress, last_prog = None, None, -1e9
        return "stopped"

    # ---------------------------------------------------------------- kết thúc phiên
    def _shutdown(self):
        now = self.now
        if self.config_sync:
            self.config_sync.stop()
        for publisher in self.streams.values():
            publisher.stop(wait=False)
        for publisher in self.streams.values():
            publisher.stop()
        self.streams.clear()
        evs = []
        for t in self.trackers:
            evs += t.reset(now, "SESSION_END")
        self._emit(evs)
        self.elog.emit(dict(eventType="SESSION_END", t=now, durationSec=round(now, 1),
                            alertCount={t.alert_type: t.count for t in self.trackers}))
        self.elog.close()
        if self.iot is not None:
            self.iot.close()                              # báo OFFLINE cho thiết bị, dừng luồng nền
        self.agg.flush()                                  # cửa sổ metrics cuối (chưa đủ 60 giây)
        self.metrics_f.close()
        if getattr(self, "survey", None) is not None:
            self.survey.end()                             # thẻ chưa trả lời -> ended_early, vào outbox trước khi dừng sender
        if getattr(self, "research_store", None) is not None:
            self.research_store.close()
        self.sender.stop(timeout=None)                    # Chờ worker xong trước khi đóng SQLite, kể cả refresh.
        st = self.outbox.stats()
        self.outbox.close()
        print(f"Outbox: đã gửi {st['sent']}, còn chờ {st['pending']}, bị từ chối {st['dead']}")
        for d in (self.det_s, self.det_f, self.ed):      # đóng model MediaPipe trước khi Python thoát
            try:
                if d is not None and d.det is not None and hasattr(d.det, "close"):
                    d.det.close()
            except Exception:
                pass
        self.cap_s.release()
        if self.cap_f is not None:
            self.cap_f.release()
        if self.logf:
            self.logf.close()
        print("Sự kiện đã ghi vào", self.o.events)
        return st
