"""
Thread Sender: vòng lặp camera chỉ bỏ dữ liệu vào hàng đợi (không chờ đĩa, không chờ mạng).

  vòng lặp camera --enqueue--> queue.Queue --> [thread Sender] --> Outbox SQLite --> POST theo lô --> server

- Gửi theo lô mỗi `interval` giây (mặc định 5), tối đa `batch_max` mục / lô.
- Sự kiện khẩn (ALERT_*, USER_AWAY/BACK) đánh thức thread để gửi ngay -> Dashboard thấy gần như tức thì.
- Lỗi mạng / 5xx / 429: giữ trong outbox, thử lại với backoff. Khi đang mất mạng, cứ 15 giây hỏi /health,
  có mạng lại là gửi bù ngay.
- 2xx: server trả {"accepted": [...], "rejected": [{"id", "reason"}]} -> mục bị từ chối đánh dấu dead.
- api_base_url = null: chỉ lưu outbox (chế độ offline), chưa gửi đi đâu.

API (giai đoạn 3 làm bằng Spring Boot, mock_server.py làm giả để thử):
  POST {base}/api/v1/telemetry/batch   Authorization: Bearer <token>   body = batch.schema.json
  GET  {base}/api/v1/health
"""
import json
import queue
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import urllib.parse
from datetime import datetime, timezone

from schema import validate
from api_session import AuthError, NoRedirect

URGENT = {"ALERT_STARTED", "ALERT_REPEATED", "ALERT_RESOLVED", "USER_AWAY", "USER_BACK"}
LOCAL_ONLY_KEYS = ("notify",)          # khoá chỉ dùng trong app, không gửi lên server
LOCAL_SURVEY_METADATA = {"userId", "deviceId", "cameraSetup"}
LOCAL_ONLY_EVENTS = {"CALIBRATION_FAILED"}   # sự kiện chỉ ghi ở máy (events.jsonl), không thuộc 10 loại của ingestion


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Sender(threading.Thread):
    def __init__(self, outbox, base_url=None, token=None, device_id="", interval=5.0, batch_max=100,
                 timeout=5.0, check_schema=True, auth=None):
        super().__init__(daemon=True, name="Sender")
        self.outbox = outbox
        self.base_url = (base_url or "").rstrip("/") or None
        self.token, self.device_id = token, device_id
        self.interval, self.batch_max, self.timeout = interval, batch_max, timeout
        self.check_schema = check_schema
        self.auth = auth
        if auth is not None:
            self.outbox.bind(auth.base_url, auth.user_id)
        self._opener = urllib.request.build_opener(NoRedirect)
        self.q = queue.Queue()
        self._wake = threading.Event()
        self._halt = threading.Event()
        self.online = None              # None = chưa thử, True / False
        self.last_error = None
        self.last_ok = None
        self.sent_total = 0
        self._diagnostic_lock = threading.Lock()
        self.last_attempt = self.last_attempt_ms = self.last_failure_code = None
        self._last_probe = 0.0
        self.probe_sec = 15.0           # đang mất mạng: bao lâu hỏi /health một lần
        self._held = None               # mục đã lấy khỏi hàng đợi nhưng chưa ghi được vào SQLite
        self.storage_error = None       # lỗi ghi Outbox gần nhất (None = đang ghi được)
        self.storage_retry_sec = 2.0    # đang lỗi ghi: bao lâu thử ghi lại một lần
        self.purge_sent_days = 7        # quy định lưu trữ (NC-13.01): mục đã gửi giữ tối đa 7 ngày rồi xoá
        self.purge_every_sec = 3600.0   # bao lâu dọn một lần; lần đầu ngay vòng đầu tiên
        self._last_purge = None

    # ------------------------------------------------------------------ gọi từ vòng lặp camera
    def enqueue_event(self, ev):
        if ev.get("eventType") in LOCAL_ONLY_EVENTS:
            return
        ev = {k: v for k, v in ev.items() if k not in LOCAL_ONLY_KEYS}
        urgent = ev.get("eventType") in URGENT
        self.q.put(("event", ev["eventId"], ev, urgent))
        if urgent:
            self._wake.set()

    def enqueue_metric(self, m):
        self.q.put(("metric", m["metricId"], m, False))

    def enqueue_survey(self, item_id, payload):
        if self.check_schema:
            body = {key: value for key, value in payload.items() if key not in LOCAL_SURVEY_METADATA}
            errors = validate("survey", body)
            if errors:
                raise ValueError("Invalid local survey: " + "; ".join(errors[:3]))
        # Persist before the scheduler marks the session final.
        self.outbox.put("survey", item_id, payload, True)
        self._wake.set()

    def configure(self, base_url=None, token=None, interval=None, batch_max=None):
        self.base_url = (base_url or "").rstrip("/") or None
        self.token = token
        if interval:
            self.interval = interval
        if batch_max:
            self.batch_max = batch_max
        self._wake.set()

    def status_text(self):
        try:
            st = self.outbox.stats()
        except sqlite3.Error:
            st = {"pending": "?"}
        if self.storage_error:
            return f"LOI GHI OUTBOX ({self.storage_error}), {st['pending']} cho gui"
        if not self.base_url:
            return f"offline mode, {st['pending']} cho gui"
        state = {True: "online", False: "MAT KET NOI", None: "..."}[self.online]
        return f"server {state}, {st['pending']} cho gui"

    # ------------------------------------------------------------------ thread
    def run(self):
        while not self._halt.is_set():
            self._wake.wait(self.storage_retry_sec if self.storage_error else self.interval)
            self._wake.clear()
            self._cycle()
        self._cycle(final=True)

    def _cycle(self, final=False):
        """Một vòng ghi + gửi. Lỗi ghi SQLite (đầy đĩa, tệp hỏng, mất quyền) không được làm chết thread:
        ghi nhận lỗi để giao diện/chẩn đoán báo đúng, giữ mục chưa ghi và thử lại ở vòng sau."""
        try:
            self._drain()
            self._maybe_purge()
            if self.base_url and (final or not self._halt.is_set()):
                if not final:
                    self._maybe_probe()
                self._flush(final=final)
        except (sqlite3.Error, OSError) as e:
            self._storage_failed(e)
        except Exception as e:                                  # lỗi lạ: báo lỗi, không để thread chết
            self._storage_failed(e)
        else:
            if self.storage_error:
                print("[sender] ghi Outbox được trở lại")
            self.storage_error = None

    def _storage_failed(self, e):
        msg = f"{type(e).__name__}: {e}"[:120]
        if self.storage_error is None:
            print("[sender] không ghi được Outbox, dữ liệu giữ trong RAM và thử lại:", msg)
        self.storage_error = msg
        with self._diagnostic_lock:
            self.last_error = "Outbox write failed: " + msg

    def stop(self, timeout=5.0):
        self._halt.set()
        self._wake.set()
        self.join(timeout)

    def _drain(self):
        while True:
            if self._held is not None:
                item, self._held = self._held, None
            else:
                try:
                    item = self.q.get_nowait()
                except queue.Empty:
                    return
            kind, item_id, payload, urgent = item
            try:
                self.outbox.put(kind, item_id, payload, urgent)
            except ValueError as e:                             # sai chủ sở hữu: lỗi vĩnh viễn, không thử lại
                print(f"[sender] bỏ {kind} {item_id}:", e)
                continue
            except Exception:
                self._held = item                               # ghi lỗi: giữ lại, vòng sau ghi trước mục mới
                raise
            if self.check_schema:
                errs = validate("event" if kind == "event" else "metrics", payload)
                if errs:
                    print(f"[sender] {kind} {item_id} sai schema, không gửi:", errs[:3])
                    self.outbox.mark_dead([(item_id, "; ".join(errs[:5]))])

    def _maybe_purge(self):
        """Xoá mục ĐÃ GỬI quá purge_sent_days ngày. Mục chờ gửi và mục dead không bị xoá ở đây."""
        now = time.time()
        if self._last_purge is not None and now - self._last_purge < self.purge_every_sec:
            return
        self._last_purge = now
        purge = getattr(self.outbox, "purge_sent", None)
        if purge is not None:
            purge(self.purge_sent_days)

    def _maybe_probe(self):
        """Đang mất mạng: 15 giây hỏi /health một lần, có mạng lại thì bỏ thời gian chờ backoff."""
        if self.online is not False or time.time() - self._last_probe < self.probe_sec:
            return
        self._last_probe = time.time()
        try:
            req = urllib.request.Request(self.base_url + "/api/v1/health")
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                if 200 <= r.status < 300:
                    self.online = True
                    self.outbox.retry_now()
                    print("[sender] có mạng lại, gửi bù dữ liệu trong outbox")
        except Exception:
            pass

    def _flush(self, final=False):
        for _ in range(1 if final else 50):      # Thoát: chỉ thử một lô; phần còn lại đã ở SQLite.
            items = self.outbox.due(self.batch_max)
            if not items:
                return
            if not self._send(items):
                return
            if self._halt.is_set():
                return

    def _send(self, items):
        started = time.monotonic()
        with self._diagnostic_lock:
            self.last_attempt = time.time()
        try:
            return self._deliver(items)
        finally:
            elapsed = round((time.monotonic() - started) * 1000)
            with self._diagnostic_lock:
                self.last_attempt_ms = elapsed if 0 <= elapsed <= 300000 else None

    def _deliver(self, items):
        surveys = [it for it in items if it[1] == "survey"]
        rest = [it for it in items if it[1] != "survey"]
        if rest and not self._deliver_telemetry(rest):
            return False
        return all(self._deliver_survey(it) for it in surveys) if surveys else True

    def _deliver_survey(self, item):
        """POST khảo sát chính chủ theo phiên. 200 = đã nhận; 4xx (trừ 408/429/401/403)
        = từ chối hẳn (dead); mất mạng/5xx/401/403 = giữ lại thử sau."""
        item_id, _, payload = item
        ids = [item_id]
        try:
            if self.auth:
                try:
                    self.outbox.assert_context(self.auth.base_url, self.auth.user_id)
                except ValueError:
                    self._fail(ids, "Outbox source mismatch", offline=True, code="SOURCE_MISMATCH")
                    return False
                if payload.get("userId") != self.auth.user_id:
                    self._fail(ids, "Outbox belongs to another user", offline=True, code="SOURCE_MISMATCH")
                    return False
            session_id = payload["session"]
            device = payload.get("deviceId", self.device_id)
            asked, reply = payload["asked_sec"], payload["reply_sec"]
            body = {
                "deviceId": device,
                "cameraSetup": payload.get("cameraSetup", "unknown"),
                "status": payload["status"],
                "answer": payload["answer"],
                "askedSec": int(asked) if asked is not None else None,
                "replySec": int(reply) if reply is not None else None,
                "questionVersion": payload["question_version"],
                "inviteProb": payload["invite_prob"],
            }
            headers = {"Content-Type": "application/json", "X-Device-Id": device}
            if self.token and not self.auth:
                headers["Authorization"] = f"Bearer {self.token}"
            req = urllib.request.Request(self.base_url + "/api/v1/research/me/surveys/" + urllib.parse.quote(session_id, safe=""),
                                         data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                         headers=headers, method="POST")
            with (self.auth.open(req, timeout=self.timeout) if self.auth else
                  self._opener.open(req, timeout=self.timeout)) as r:
                r.read()
                if r.status != 200:
                    raise ValueError("Unexpected status")
        except urllib.error.HTTPError as e:
            retry = e.code >= 500 or e.code in (401, 403, 404, 408, 429)   # 404: server chưa có API khảo sát, giữ lại chờ
            if retry:
                code = "AUTH_REQUIRED" if e.code in (401, 403) else "THROTTLED" if e.code == 429 else "HTTP_SERVER"
                self._fail(ids, f"HTTP {e.code}", offline=e.code >= 500 or e.code in (408, 429), code=code)
                return False
            self.outbox.mark_dead([(item_id, f"HTTP {e.code}")])
            return True
        except AuthError as e:
            self._fail(ids, str(e), offline=True, code="AUTH_REQUIRED")
            return False
        except Exception:
            self._fail(ids, "Survey unavailable or invalid response", offline=True)
            return False
        self.outbox.mark_sent(ids)
        with self._diagnostic_lock:
            self.online, self.last_ok, self.last_error, self.last_failure_code = True, time.time(), None, None
            self.sent_total += 1
        return True

    def _deliver_telemetry(self, items):
        body = {"schemaVersion": "1.0", "deviceId": self.device_id, "sentAt": _now_iso(),
                "events": [p for _, k, p in items if k == "event"],
                "metrics": [p for _, k, p in items if k == "metric"]}
        ids = [i for i, _, _ in items]
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json", "X-Device-Id": self.device_id}
        try:
            if self.auth:
                try:
                    self.outbox.assert_context(self.auth.base_url, self.auth.user_id)
                except ValueError:
                    self._fail(ids, "Outbox source mismatch", offline=True, code="SOURCE_MISMATCH")
                    return False
            if self.auth and any(payload.get("userId") != self.auth.user_id for _, _, payload in items):
                self._fail(ids, "Outbox belongs to another user; use that account or a separate --outbox", offline=True, code="SOURCE_MISMATCH")
                return False
            if self.token and not self.auth:
                headers["Authorization"] = f"Bearer {self.token}"
            req = urllib.request.Request(self.base_url + "/api/v1/telemetry/batch", data=data, headers=headers,
                                         method="POST")
            with (self.auth.open(req, timeout=self.timeout) if self.auth else
                  self._opener.open(req, timeout=self.timeout)) as r:
                raw = r.read()
            res = json.loads(raw) if raw else {}
            accepted, rejected_items = res["accepted"], res["rejected"]
            if not isinstance(accepted, list) or not isinstance(rejected_items, list):
                raise ValueError("Invalid acknowledgement")
            rejected = {r["id"]: r.get("reason", "rejected") for r in rejected_items}
            if (len(set(accepted)) != len(accepted) or len(rejected) != len(rejected_items)
                    or set(accepted) & rejected.keys() or set(accepted) | rejected.keys() != set(ids)):
                raise ValueError("Incomplete acknowledgement")
        except urllib.error.HTTPError as e:
            if e.code == 413 and self.batch_max > 1:             # lô quá lớn -> chia nhỏ
                self.batch_max = max(1, self.batch_max // 2)
                return True
            code = "AUTH_REQUIRED" if e.code in (401,403) else "THROTTLED" if e.code == 429 else "HTTP_SERVER" if e.code >= 500 else "HTTP_CLIENT"
            self._fail(ids, f"HTTP {e.code}", offline=e.code >= 500 or e.code in (408, 429), code=code)
            return False
        except AuthError as e:
            self._fail(ids, str(e), offline=True, code="AUTH_REQUIRED")
            return False
        except Exception:                                       # Không ghi URL/token vào outbox/log.
            self._fail(ids, "Telemetry unavailable or invalid response", offline=True)
            return False
        self.outbox.mark_dead(list(rejected.items()))
        ok = accepted
        self.outbox.mark_sent(ok)
        if self.online is not True:
            print("[sender] đã kết nối server")
        with self._diagnostic_lock:
            self.online, self.last_ok, self.last_error = True, time.time(), None
            self.last_failure_code = None
            self.sent_total += len(ok)
        return True

    def _fail(self, ids, err, offline, code="NETWORK_OR_RESPONSE"):
        self.outbox.mark_failed(ids, err)
        if offline and self.online is not False:
            print("[sender] mất kết nối server, dữ liệu giữ trong outbox:", err)
        if offline:
            self.online = False
        with self._diagnostic_lock:
            self.last_error = err
            self.last_failure_code = code

    def diagnostics(self, stats=None, config_ms=None):
        if self.auth:
            try:
                self.outbox.assert_context(self.auth.base_url,self.auth.user_id)
            except ValueError:
                return None  # Queue metadata from another owner/server must not leave this machine.
        stats = self.outbox.stats(include_diagnostics=True) if stats is None else stats
        def timestamp(value):
            return datetime.fromtimestamp(value, timezone.utc).isoformat() if value is not None else None
        with self._diagnostic_lock:
            failure = self.last_failure_code
            state = ('NO_SERVER' if not self.base_url else failure if failure in ('AUTH_REQUIRED','SOURCE_MISMATCH')
                     else 'RETRYING' if failure or self.storage_error else 'OK' if self.last_ok is not None else 'NOT_SENT')
            queued = self.q.qsize() + (self._held is not None)
            return dict(version=1, deliveryState=state, queued=queued, pending=stats['pending'],
                retrying=stats.get('retrying',0), dead=stats['dead'], acceptedSinceStart=self.sent_total,
                lastAttemptAt=timestamp(self.last_attempt), lastAcceptedAt=timestamp(self.last_ok),
                oldestPendingAt=timestamp(stats.get('oldestPendingAt')), lastAttemptMs=self.last_attempt_ms,
                configFetchApplyMs=config_ms, lastFailureCode=failure)
