"""Báo cáo hàng đợi Outbox trên máy (CHỈ ĐỌC) cho quy trình xử lý mục `dead` (NC-10.07).

    python outbox_report.py                       # quét thư mục dữ liệu của app
    python outbox_report.py D:\\path\\outbox-xxxx.db --csv out\\dead_items.csv

Mỗi tệp outbox-*.db in: máy chủ + tài khoản sở hữu, số mục chờ / đã gửi / bị từ chối (dead), mục chờ cũ nhất,
các mục chờ quá --stale-days ngày (mặc định 30, theo quy định đề xuất), và mục dead gom theo lý do từ chối.
--csv ghi danh sách mục dead + mục chờ quá hạn (id, loại, thời điểm tạo, số lần thử, lỗi cuối, userId, deviceId)
để đối chiếu với log máy chủ. Script mở SQLite ở chế độ read-only: không sửa, không xoá, không gửi lại.
"""
import argparse
import collections
import csv
import glob
import json
import os
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def default_dirs():
    out = [os.path.join(HERE, "out")]
    try:
        sys.path.insert(0, HERE)
        from runtime_paths import data_directory
        out.insert(0, str(data_directory()))
    except Exception:
        pass
    return out


def find_dbs(paths):
    dbs = []
    for p in paths:
        if os.path.isdir(p):
            dbs += sorted(glob.glob(os.path.join(p, "**", "outbox*.db"), recursive=True))
        elif os.path.isfile(p):
            dbs.append(p)
    return list(dict.fromkeys(os.path.abspath(d) for d in dbs))


def read_db(path, stale_days=30, now=None):
    now = now or time.time()
    uri = "file:" + os.path.abspath(path).replace("\\", "/") + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    try:
        ctx = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='outbox_context'").fetchone():
            ctx = db.execute("SELECT server, owner FROM outbox_context WHERE singleton=1").fetchone()
        rows = db.execute("SELECT id, kind, payload, created_at, attempts, sent_at, dead, last_error FROM outbox").fetchall()
    finally:
        db.close()
    items, counts = [], collections.Counter()
    for i, kind, payload, created, attempts, sent, dead, err in rows:
        state = "sent" if sent is not None else "dead" if dead else "pending"
        counts[state] += 1
        stale = state == "pending" and created is not None and now - created > stale_days * 86400
        if state == "dead" or stale:
            try:
                pl = json.loads(payload)
            except Exception:
                pl = {}
            items.append(dict(db=os.path.basename(path), id=i, kind=kind, state="dead" if state == "dead" else "pending_stale",
                              created=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(created)) if created else "",
                              age_days=round((now - created) / 86400, 1) if created else None, attempts=attempts,
                              last_error=err or "", user_id=pl.get("userId"), device_id=pl.get("deviceId"),
                              event_type=pl.get("eventType") or pl.get("type")))
    pending_created = [r[3] for r in rows if r[5] is None and not r[6] and r[3] is not None]
    return dict(path=path, server=ctx[0] if ctx else None, owner=ctx[1] if ctx else None, counts=dict(counts),
                oldest_pending_days=round((now - min(pending_created)) / 86400, 1) if pending_created else None,
                items=items)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="*", help="tệp outbox*.db hoặc thư mục (mặc định: thư mục dữ liệu của app)")
    ap.add_argument("--stale-days", type=float, default=30)
    ap.add_argument("--csv", default=None)
    a = ap.parse_args(argv)
    dbs = find_dbs(a.paths or default_dirs())
    if not dbs:
        print("Không thấy tệp outbox*.db"); return 1
    all_items = []
    for p in dbs:
        try:
            r = read_db(p, a.stale_days)
        except sqlite3.DatabaseError as e:
            print(f"\n{p}: không đọc được ({e}) — giữ nguyên tệp, sao lưu trước khi xử lý.")
            continue
        c = r["counts"]
        print(f"\n{p}\n  máy chủ: {r['server'] or '-'} | tài khoản: {r['owner'] or '-'}")
        print(f"  chờ gửi {c.get('pending', 0)} | đã gửi {c.get('sent', 0)} | bị từ chối (dead) {c.get('dead', 0)}"
              f" | mục chờ cũ nhất: {r['oldest_pending_days'] if r['oldest_pending_days'] is not None else '-'} ngày")
        stale = [x for x in r["items"] if x["state"] == "pending_stale"]
        if stale:
            print(f"  ⚠ {len(stale)} mục chờ quá {a.stale_days:g} ngày: kiểm nguyên nhân (mạng, đăng nhập, máy chủ) và ghi nhận")
        dead = [x for x in r["items"] if x["state"] == "dead"]
        for err, n in collections.Counter(x["last_error"] for x in dead).most_common():
            print(f"  dead × {n}: {err or '(không có lý do)'}")
        all_items += r["items"]
    if a.csv:
        os.makedirs(os.path.dirname(os.path.abspath(a.csv)), exist_ok=True)
        cols = ["db", "id", "kind", "state", "created", "age_days", "attempts", "last_error", "user_id", "device_id", "event_type"]
        with open(a.csv, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(all_items)
        print(f"\nĐã ghi {len(all_items)} dòng vào {a.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
