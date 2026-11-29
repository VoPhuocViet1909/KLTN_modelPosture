"""Sender dọn mục đã gửi quá 7 ngày (quy định NC-13.01), không đụng mục chờ / dead:  python tests/test_outbox_purge.py"""
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from outbox import Outbox  # noqa: E402
from sender import Sender  # noqa: E402

DAY = 86400


def _ids(box):
    with box._lock:
        return {r[0] for r in box.db.execute("SELECT id FROM outbox")}


def _insert(box, item_id, created, sent=None, dead=0):
    with box._lock:
        box.db.execute("INSERT INTO outbox(id, kind, payload, created_at, sent_at, dead) VALUES(?,?,?,?,?,?)",
                       (item_id, "metric", '{"userId": "owner-a"}', created, sent, dead))


def test_purge_only_old_sent_items_and_throttled():
    now = time.time()
    with tempfile.TemporaryDirectory() as d, closing(Outbox(str(Path(d) / "outbox.db"))) as box:
        box.bind("https://example.invalid", "owner-a")
        _insert(box, "sent-8d", now - 9 * DAY, sent=now - 8 * DAY)
        _insert(box, "sent-1d", now - 2 * DAY, sent=now - 1 * DAY)
        _insert(box, "pending-30d", now - 30 * DAY)
        _insert(box, "dead-20d", now - 20 * DAY, dead=1)
        s = Sender(box, None, check_schema=False)          # base_url None: chỉ ghi/dọn Outbox, không gửi
        s._cycle()
        assert _ids(box) == {"sent-1d", "pending-30d", "dead-20d"}, _ids(box)
        _insert(box, "sent-10d", now - 11 * DAY, sent=now - 10 * DAY)
        s._cycle()                                          # chưa hết purge_every_sec: chưa dọn lại
        assert "sent-10d" in _ids(box)
        s._last_purge -= s.purge_every_sec + 1
        s._cycle()
        assert _ids(box) == {"sent-1d", "pending-30d", "dead-20d"}, _ids(box)


def test_purge_error_is_reported_not_fatal():
    class Broken(Outbox):
        def purge_sent(self, older_than_days=7):
            raise OSError("disk I/O error")
    with tempfile.TemporaryDirectory() as d, closing(Broken(str(Path(d) / "outbox.db"))) as box:
        box.bind("https://example.invalid", "owner-a")
        s = Sender(box, None, check_schema=False)
        s._cycle()
        assert s.storage_error and "disk I/O error" in s.storage_error


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t(); print("OK ", t.__name__)
    print(f"{len(tests)}/{len(tests)} test đạt")
