"""Hiệu chỉnh khoảng cách từ một mốc đo thật, chỉ dùng tại máy."""
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
from contextlib import closing

import cv2
import numpy as np

from distance import EyeDistance, EYE_SIZES_MM

MIN_CM, MAX_CM = 20, 150
SAMPLE_SECONDS, MIN_SAMPLES = 2.8, 12
MAX_MOTION_RATIO = .12


def valid_cm(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and MIN_CM <= value <= MAX_CM)


def capture_identity(source):
    """Lấy serial USB của đúng video node. Số thứ tự, tên model và đường dẫn USB riêng lẻ không đủ."""
    if not sys.platform.startswith("linux") or not re.fullmatch(r"[0-9]+", str(source)):
        return None
    device = f"video{int(source)}"
    try:
        node = Path("/dev", device).stat()
        link = Path("/sys/class/video4linux", device)
        parent = (link / "device").resolve(strict=True)
        index = (link / "index").read_text().strip()
        for usb in (parent, *parent.parents):
            if (usb / "idVendor").is_file() and (usb / "idProduct").is_file():
                serial = (usb / "serial").read_text().strip()
                if not serial or set(serial) == {"0"}:
                    return None
                key = ((usb / "idVendor").read_text().strip(), (usb / "idProduct").read_text().strip(),
                       serial, index, str(usb))
                return key, (node.st_ino, node.st_rdev)
    except OSError:
        return None
    return None


def capture_backend(capture):
    try:
        return capture.getBackendName()
    except (AttributeError, RuntimeError, cv2.error):
        return ""


def verified_camera(before, after, backend):
    """OpenCV V4L2 dùng /dev/videoN cho nguồn số. Kiểm serial trước và sau lần mở."""
    return before[0] if before and before == after and backend == "V4L2" else None


class RulerProfiles:
    """Lưu riêng theo hệ điều hành, người dùng, vị trí, camera và chế độ ảnh."""
    def __init__(self, path, owner):
        self.path = Path(path)
        self.owner = tuple(owner)

    def _key(self, camera, geometry):
        return json.dumps((1, self.owner, camera, geometry), separators=(",", ":"))

    def load(self, camera, geometry):
        if not camera or not self.path.is_file():
            return None
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT kind,focal,enabled FROM ruler WHERE identity=?",
                (self._key(camera, geometry),),
            ).fetchone()
        if row and row[2] and row[0] in EYE_SIZES_MM and isinstance(row[1], (int, float)) and math.isfinite(row[1]) and row[1] > 0:
            return row[0], row[1]
        return None

    def save(self, camera, geometry, fit):
        if not camera:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS ruler(identity TEXT PRIMARY KEY, kind TEXT, focal REAL, enabled INT)")
            key = self._key(camera, geometry)
            if fit is None:
                db.execute("UPDATE ruler SET enabled=0 WHERE identity=?", (key,))
            else:
                db.execute("INSERT INTO ruler VALUES(?,?,?,1) ON CONFLICT(identity) DO UPDATE SET "
                           "kind=excluded.kind,focal=excluded.focal,enabled=1", (key, *fit))


class DistanceRuler:
    """Chạy trong vòng lặp camera. Mẫu thử chỉ vào estimator chính khi người dùng lưu."""
    def __init__(self, eye, profiles, camera, backend, default=False):
        self.eye, self.profiles, self.camera, self.backend = eye, profiles, camera, backend
        self.geometry = None
        self.use_default = default
        self.phase = None
        self.started = None
        self.known_cm = None
        self.samples = {}
        self.trial = None
        self.preview = None
        self.note = ""
        self._reported = None

    def on_geometry(self, frame, fourcc, zoom):
        geometry = (*frame.shape, str(frame.dtype), self.backend,
                    *(value if math.isfinite(value) else None for value in (fourcc, zoom)))
        if geometry == self.geometry:
            return False
        changed = self.geometry is not None
        if changed and self.phase in ("collecting", "result"):
            self._fail("Cấu hình hình ảnh camera đã đổi. Giữ nguyên camera rồi thử lại.")
        self.geometry = geometry
        self.eye.ruler_fit = None
        self.eye.ruler_default = True
        try:
            if self.use_default:
                self.profiles.save(self.camera, geometry, None)
            else:
                self.eye.ruler_fit = self.profiles.load(self.camera, geometry)
        except (OSError, sqlite3.Error):
            # Không đọc được hồ sơ thì phép ước lượng mặc định vẫn dùng được.
            pass
        return changed

    def command(self, action, value=None):
        if action == "open":
            self._clear("ready")
        elif action == "start" and valid_cm(value):
            self._clear("collecting")
            self.known_cm = value
        elif action == "cancel":
            self._clear(None)
        elif action == "save" and self.phase == "result" and self.geometry is not None:
            fit = (self.trial.kind, self.trial.focal)
            try:
                self.profiles.save(self.camera, self.geometry, fit)
            except (OSError, sqlite3.Error):
                self.note = "Chưa lưu được kết quả. Kiểm tra quyền ghi rồi bấm Lưu lại."
                return False
            self.eye.ruler_fit = fit
            self.eye.ruler_default = False
            self.use_default = False
            self._clear("saved")
            return True
        return False

    def sample(self, now, px, kind, width):
        if self.phase == "result":
            cm = self.trial.to_cm(px, kind, width) if kind == self.trial.kind else math.nan
            self.preview = round(cm, 1) if math.isfinite(cm) else None
            return
        if self.phase != "collecting":
            return
        if self.started is None:
            self.started = now
        if kind in EYE_SIZES_MM and math.isfinite(px) and px > 1:
            self.samples.setdefault(kind, []).append((now, px))
        if now - self.started < SAMPLE_SECONDS:
            return
        if not self.samples or max(record[-1][0] for record in self.samples.values()) < now - .7:
            self._fail("Chưa thấy rõ mắt trên camera trước. Nhìn vào camera và thử lại.")
            return
        sufficiently_sampled = False
        for method in EYE_SIZES_MM:  # Ưu tiên mống mắt nếu đủ dữ liệu ổn định.
            points = self.samples.get(method, ())
            if len(points) < MIN_SAMPLES or points[-1][0] < now - .7 or points[-1][0] - points[0][0] < 1:
                continue
            sufficiently_sampled = True
            values = np.array([px for _, px in points])
            median = float(np.median(values))
            if float(np.mean(np.abs(values / median - 1) <= MAX_MOTION_RATIO)) < .8:
                continue
            accepted = values[np.abs(values / median - 1) <= MAX_MOTION_RATIO]
            if len(accepted) < MIN_SAMPLES:
                continue
            candidate = EyeDistance("", use_face=False)
            candidate.calibrate(accepted, [method] * len(accepted), known_cm=self.known_cm)
            if candidate.focal is None:
                continue
            self.trial, self.phase = candidate, "result"
            self.preview = None
            return
        self._fail("Số đo thay đổi nhiều. Giữ đầu yên rồi thử lại." if sufficiently_sampled
                   else "Chưa đủ mẫu mắt hợp lệ. Giữ mặt rõ trong khung và thử lại.")

    def status(self, now):
        elapsed = now - self.started if self.started is not None else 0
        progress = min(99, int(100 * elapsed / SAMPLE_SECONDS)) if self.phase == "collecting" else 0
        status = dict(phase=self.phase, progress=progress, note=self.note, known_cm=self.known_cm,
                      preview=self.preview, persistent=bool(self.camera))
        if status == self._reported:
            return None
        self._reported = status
        return status

    def _clear(self, phase):
        self.phase, self.started, self.trial, self.preview = phase, None, None, None
        self.samples, self.note, self.known_cm = {}, "", None

    def _fail(self, reason):
        self._clear("failed")
        self.note = reason
