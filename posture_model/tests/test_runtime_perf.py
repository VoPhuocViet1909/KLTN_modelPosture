"""Kiểm check_runtime_perf.py (NC-10) không cần camera:  python tests/test_runtime_perf.py"""
import json
import os
import sys
import tempfile
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import engine as engine_mod  # noqa: E402
import check_runtime_perf as perf  # noqa: E402
from engine import EngineOptions, PostureEngine  # noqa: E402
from fake_pose import FakePoseDetector, make_blank_video, write_config  # noqa: E402
from notifier import NotifierBase  # noqa: E402


class QuietNotifier(NotifierBase):
    def __call__(self, ev):
        pass


def test_recorder_and_notifier_with_real_engine():
    """Engine thật + video trắng + landmark giả: GOOD -> BAD (5–12 s) -> GOOD. Bộ ghi phải bắt đủ khung và ALERT_STARTED."""
    engine_mod.PoseDetector = FakePoseDetector
    with tempfile.TemporaryDirectory() as d:
        video = os.path.join(d, "v.avi"); make_blank_video(video, 20)
        opts = EngineOptions(side_video=video, front="-1", config=write_config(os.path.join(d, "cfg.json")),
                             events=os.path.join(d, "ev.jsonl"), metrics_out=os.path.join(d, "m.jsonl"),
                             outbox=os.path.join(d, "ob.db"), send=False)
        rec = perf.PerfRecorder()
        eng = PostureEngine(opts, notifier=QuietNotifier(), listener=rec)
        notif = eng.notifier = perf.RecordingNotifier(eng.notifier)
        eng.want_frames = True
        assert eng.run() == "video_end"
        assert len(rec.frames) >= 20 * 30 * 0.9, len(rec.frames)          # mỗi vòng lặp một on_frame
        assert [e[1] for e in notif.seen].count("ALERT_STARTED") == 1, notif.seen
        assert any(s[1] == "BAD" for s in rec.states) and any(s[1] == "GOOD" for s in rec.states)
        st = perf.fps_stats(rec.frames)
        assert st["n_frames"] == len(rec.frames) and st["fps_mean"] > 0 and st["frame_ms_p95"] >= st["frame_ms_p50"]


def test_stats():
    t = [i * 0.1 for i in range(101)]                       # 10 fps đều
    st = perf.fps_stats(t)
    assert abs(st["fps_mean"] - 10) < 1e-6 and abs(st["frame_ms_p95"] - 100) < 1e-6 and st["seconds"] == 10
    st = perf.fps_stats(t, 2.0, 4.0)
    assert st["n_frames"] == 21
    assert perf.fps_stats([1.0]) == dict(n_frames=1)
    tr = [dict(alert_s=6.0 + i * 0.1, cue_to_bad_s=1.0, bad_to_alert_s=5.0 + i * 0.1) for i in range(10)] + [dict(alert_s=None)]
    lat = perf.latency_stats(tr)
    assert lat["n_trials"] == 11 and lat["n_alerted"] == 10
    assert abs(lat["alert_s"]["p50"] - 6.45) < 1e-9 and abs(lat["alert_s"]["max"] - 6.9) < 1e-9


def test_make_config_keeps_timing_and_disables_cooldown_and_server():
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "a.json")
        json.dump(dict(alert_sec=5, clear_sec=3, cooldown_sec=60, api_base_url="http://x", api_token="t"), open(src, "w"))
        cfg = perf.make_config(src, os.path.join(d, "b.json"))
        saved = json.load(open(os.path.join(d, "b.json")))
        assert cfg == saved and saved["alert_sec"] == 5 and saved["clear_sec"] == 3
        assert saved["cooldown_sec"] == 0 and saved["api_base_url"] is None and saved["api_token"] is None


def test_run_trial_measures_cue_to_bad_and_alert():
    """Giả lập engine: GOOD đều đặn; sau tín hiệu 0,3 s chuyển BAD, 1,0 s có ALERT_STARTED."""
    perf.beep = lambda times=1: None
    rec, notif = perf.PerfRecorder(), perf.RecordingNotifier(QuietNotifier())
    stop = threading.Event()
    cue_seen = {}

    def feeder():
        while not stop.is_set():
            now = time.perf_counter()
            if "t" not in cue_seen and len(notif.seen) == 0 and getattr(perf, "_cue", None):
                cue_seen["t"] = perf._cue
            state = "GOOD"
            if "t" in cue_seen and now - cue_seen["t"] >= 0.3:
                state = "BAD"
                if now - cue_seen["t"] >= 1.0 and not notif.seen:
                    notif({"eventType": "ALERT_STARTED", "notify": True, "alertType": "NECK"})
            rec.on_state(dict(state=state, calibrating=False, pBad=0.9 if state == "BAD" else 0.1))
            time.sleep(0.02)

    orig_pc = time.perf_counter
    real_print = print

    def spy_print(*a, **k):                 # ghi thời điểm phát tín hiệu "NGỒI SAI" để feeder phản ứng
        if a and isinstance(a[0], str) and a[0].startswith(">>> NGỒI SAI"):
            perf._cue = orig_pc()
        real_print(*a, **k)

    perf.print = spy_print
    th = threading.Thread(target=feeder, daemon=True); th.start()
    try:
        args = types.SimpleNamespace(timeout=5.0, good_hold=0.2, cue_delay=(0.0, 0.05), recover=0.0)
        row = perf.run_trial(rec, notif, 1, 1, args)
    finally:
        stop.set(); th.join(1); del perf.print; perf._cue = None
    assert row["note"] == "", row
    assert 0.25 <= row["cue_to_bad_s"] <= 0.6, row
    assert 0.95 <= row["alert_s"] <= 1.4, row
    assert abs(row["alert_s"] - row["cue_to_bad_s"] - row["bad_to_alert_s"]) < 1e-9


def test_summarize_writes_files():
    with tempfile.TemporaryDirectory() as d:
        rec = perf.PerfRecorder(); rec.frames = [i / 15 for i in range(300)]
        args = types.SimpleNamespace(side="1", front="-1", trials=2)
        trials = [dict(trial=1, alert_s=6.2, cue_to_bad_s=1.1, bad_to_alert_s=5.1), dict(trial=2, alert_s=None, note="timeout")]
        perf.summarize(d, rec, None, trials, 1.0, 15.0, args, dict(alert_sec=5, clear_sec=3))
        s = json.load(open(os.path.join(d, "summary.json"), encoding="utf-8"))
        assert s["latency"]["n_alerted"] == 1 and abs(s["fps_work_phase"]["fps_mean"] - 15) < 1e-6
        md = open(os.path.join(d, "summary.md"), encoding="utf-8").read()
        assert "1/2" in md and "15.0" in md


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t0 = time.time(); t(); print(f"OK  {t.__name__}  ({time.time() - t0:.1f}s)")
    print(f"{len(tests)}/{len(tests)} test đạt")
