"""Kiểm outbox_report.py (chỉ đọc):  python tests/test_outbox_report.py"""
import csv
import hashlib
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import outbox_report as R  # noqa: E402
from outbox import Outbox  # noqa: E402


def test_report_counts_dead_stale_and_is_read_only():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "outbox-x.db")
        ob = Outbox(p)
        ob.bind("http://srv", "u1")
        now = time.time()
        rows = [("a", now - 40 * 86400, None, 0, None), ("b", now - 1 * 86400, None, 0, None),
                ("c", now - 2 * 86400, now - 86400, 0, None), ("d", now - 3 * 86400, None, 1, "schema: thiếu userId"),
                ("e", now - 3 * 86400, None, 1, "schema: thiếu userId")]
        for i, created, sent, dead, err in rows:
            ob.db.execute("INSERT INTO outbox(id, kind, payload, created_at, sent_at, dead, last_error) VALUES(?,?,?,?,?,?,?)",
                          (i, "metric", '{"userId": "u1", "deviceId": "dev"}', created, sent, dead, err))
        ob.close()
        before = hashlib.sha256(open(p, "rb").read()).hexdigest()
        r = R.read_db(p, 30, now)
        assert r["server"] == "http://srv" and r["owner"] == "u1"
        assert r["counts"] == {"pending": 2, "sent": 1, "dead": 2}
        assert abs(r["oldest_pending_days"] - 40) < 0.01
        assert sorted((x["id"], x["state"]) for x in r["items"]) == [("a", "pending_stale"), ("d", "dead"), ("e", "dead")]
        out = os.path.join(d, "r", "dead.csv")
        assert R.main([p, "--csv", out]) == 0
        got = list(csv.DictReader(open(out, encoding="utf-8-sig")))
        assert {g["id"] for g in got} == {"a", "d", "e"} and all(g["user_id"] == "u1" for g in got)
        assert hashlib.sha256(open(p, "rb").read()).hexdigest() == before        # không đổi tệp


def test_bad_file_is_reported_not_modified():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "outbox-bad.db")
        open(p, "wb").write(b"khong phai sqlite" * 100)
        assert R.main([p]) == 0
        assert open(p, "rb").read() == b"khong phai sqlite" * 100
        assert R.main([os.path.join(d, "khong_co")]) == 1


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t(); print("OK ", t.__name__)
    print(f"{len(tests)}/{len(tests)} test đạt")
