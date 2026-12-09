"""
Thông báo trên máy người dùng, tăng dần theo mức độ của sự kiện:

  LOW    : banner trên cửa sổ app + thông báo hệ thống (toast)
  MEDIUM : + tiếng bíp
  HIGH   : + hộp thoại nổi lên trên cùng (chỉ 1 hộp thoại tại một thời điểm)

Toast dùng thư viện `plyer` nếu có (pip install plyer), không có thì bỏ qua. Bíp / hộp thoại dùng API Windows,
chạy ở thread riêng để không làm chậm vòng lặp camera. Trên Linux/macOS chỉ in ra console.
"""
import os
import threading
import time
import unicodedata
import math
from datetime import datetime
from posture_guidance import neck_reminder
from notification_policy import NotificationPolicy

from ui.tokens import labels

# Tên + lời nhắc lấy từ ui/labels.json (khớp ALERT_LABEL của web và bảng 3.5 KeHoach_NgonNguThietKe.md).
# Lời nhắc theo mức (messages["1"|"2"|"3"]); thiếu thì lùi về mức thấp hơn, cuối cùng về "message".
MESSAGES = {k: (v["label"], v["message"]) for k, v in labels()["alert"].items()}
MESSAGES_BY_LEVEL = {k: v.get("messages", {}) for k, v in labels()["alert"].items()}


def message_for_level(alert_type, level):
    """Chọn câu theo level; thiếu mức thì lùi xuống mức thấp hơn, không có nữa thì dùng "message"."""
    by_level = MESSAGES_BY_LEVEL.get(alert_type, {})
    try:
        level = int(level)
    except (TypeError, ValueError):
        level = 1
    for lv in range(level, 0, -1):
        if str(lv) in by_level:
            return by_level[str(lv)]
    return MESSAGES[alert_type][1]


def ascii_vi(s):
    """Bỏ dấu tiếng Việt để vẽ bằng cv2.putText (không hỗ trợ Unicode)."""
    s = s.replace("đ", "d").replace("Đ", "D")
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def format_message(ev, cfg=None, tips=None):
    title, body = MESSAGES.get(ev.get("alertType"), ("Cảnh báo", "Hãy điều chỉnh tư thế."))
    if ev.get("alertType") in MESSAGES:
        body = message_for_level(ev["alertType"], ev.get("level", 1))
    data = dict(ev)
    data.setdefault("distanceCm", (ev.get("snapshot") or {}).get("distanceCm", "?"))
    data.setdefault("sittingMin", 0)
    data["limit"] = cfg["distance_on_cm"] if cfg is not None else 50
    try:
        body = body.format(**data)
    except (KeyError, ValueError):
        pass
    local_neck = ev.get("alertType") == "NECK_TRUNK" and "currentClass" in ev
    if local_neck:
        title, body = neck_reminder(ev["currentClass"], ev.get("consistentClass"), ev["reminderNumber"])
    number = ev.get("reminderNumber")
    if number is not None and number > 1:
        title += f" · Nhắc lần {number}"
    elif number is None and ev.get("eventType") == "ALERT_REPEATED":
        title += labels()["ui"]["repeat_suffix"].format(level=ev.get("level", 2))
    evidence = explanation(ev)
    tip = tips.tip_for(ev.get("alertType")) if tips is not None and ev.get("eventType") in ("ALERT_STARTED", "ALERT_REPEATED") else None
    return title, body + ('\n' + evidence if evidence else '') + ('\nMẹo: ' + tip if tip else '')


def explanation(ev):
    """Use measured values only; a binary classifier cannot name a specific cause."""
    facts = []
    if ev.get('alertType') == 'NECK_TRUNK' and 'currentClass' not in ev:
        facts.append('Mô hình nhận diện tư thế sai; chưa phân loại nguyên nhân cụ thể.')
    snapshot = ev.get('snapshot') or {}
    for kind, key, label, unit in [('TOO_CLOSE', 'distanceCm', 'Khoảng cách đo được', 'cm'),
                                  ('SHOULDER_TILT', 'tiltRel', 'Độ lệch vai đo được', '°')]:
        value = snapshot.get(key)
        if ev.get('alertType') == kind and isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value):
            facts.append(f'{label}: {value:.1f}{unit}.')
    if ev.get('alertType') in ('NECK_TRUNK', 'TOO_CLOSE', 'SHOULDER_TILT') and ev.get('startedAt') and ev.get('ts'):
        try:
            elapsed = (datetime.fromisoformat(ev['ts'].replace('Z', '+00:00')) - datetime.fromisoformat(ev['startedAt'].replace('Z', '+00:00'))).total_seconds()
            if math.isfinite(elapsed) and elapsed >= 0:
                facts.append(f'Đợt cảnh báo đã kéo dài {elapsed:.0f} giây.')
        except (ValueError, TypeError, AttributeError):
            pass
    return ' '.join(facts)


class NotifierBase:
    """Giao diện thông báo. Engine gọi notifier(ev) cho mỗi sự kiện từ EventLog (kể cả sự kiện không cần báo, lọc theo
    ev['notify']). Bản OpenCV/plyer bên dưới (Notifier) dùng cho CLI; giao diện Qt có bản riêng (ui/qt_notifier.py)."""

    def __call__(self, ev):
        raise NotImplementedError

    def active_banner(self):
        """(tiêu đề, nội dung, mức) đang hiện hoặc None."""
        return None


class Notifier(NotifierBase):
    BANNER_SEC = 6

    def __init__(self, cfg, iot=None):
        self.cfg = cfg
        self.tips = None                # HealthTips: mẹo từ bảng tri thức sức khỏe (không bắt buộc)
        self.policy = NotificationPolicy()
        self.iot = iot                  # IotNotifier: thiết bị ESP32 đang kêu thì máy tính không bíp nữa
        self.banner = None              # (hết hạn lúc, tiêu đề, nội dung, mức)
        self._popup_open = False
        self._is_win = os.name == "nt"
        try:
            from plyer import notification
            self._toast = notification
        except Exception:
            self._toast = None

    # gọi từ EventLog (listener)
    def __call__(self, ev):
        if not ev.get("notify"):
            return
        title, body = format_message(ev, self.cfg, self.tips)
        sev = ev.get("severity", "LOW")
        channels = self.policy.decide()
        self.banner = (time.time() + self.BANNER_SEC, title, body, sev)
        print(f"[{time.strftime('%H:%M:%S')}] {sev}: {title} – {body}")
        if self.cfg["notify_toast"] and channels['toast']:
            self._run(self._show_toast, title, body)
        if sev in ("MEDIUM", "HIGH") and self.cfg["notify_sound"] and channels['sound'] and not (self.iot and self.iot.mutes_pc_beep):
            self._run(self._beep, sev)
        if sev == "HIGH" and self.cfg["notify_popup"] and channels['popup'] and not self._popup_open:
            self._popup_open = True
            self._run(self._popup, title, body)

    def active_banner(self):
        if self.banner and time.time() < self.banner[0]:
            return self.banner[1:]
        return None

    # ------------------------------------------------------------------
    @staticmethod
    def _run(fn, *args):
        threading.Thread(target=fn, args=args, daemon=True).start()

    def _show_toast(self, title, body):
        if self._toast is None:
            return
        try:
            self._toast.notify(title=title, message=body, app_name="Posture Monitor", timeout=5)
        except Exception:
            pass

    def _beep(self, sev):
        if self._is_win:
            import winsound
            for _ in range(2 if sev == "HIGH" else 1):
                winsound.Beep(1000, 250)
                time.sleep(0.1)
        else:
            print("\a", end="", flush=True)

    def _popup(self, title, body):
        try:
            if self._is_win:
                import ctypes
                MB_ICONWARNING, MB_TOPMOST, MB_SETFOREGROUND = 0x30, 0x40000, 0x10000
                ctypes.windll.user32.MessageBoxW(0, body, title, MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND)
        finally:
            self._popup_open = False
