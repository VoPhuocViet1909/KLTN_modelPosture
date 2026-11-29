"""NC-10: đo FPS toàn luồng và độ trễ từ lúc đổi sang ngồi sai đến lúc có lời nhắc, trên máy thật với webcam.

Chạy trong posture_model/ (không cần đăng nhập, không gửi dữ liệu lên máy chủ):

    python check_runtime_perf.py --side 1 --front 0 --trials 10 --out out/perf_P11
    python check_runtime_perf.py --side 1 --front -1 ...      # không dùng cam trước

Quy trình (script in hướng dẫn và kêu bíp):
  1. Hiệu chỉnh như app: ngồi chuẩn, nhìn giữa màn hình đến khi hết đếm.
  2. Đo FPS: ngồi làm việc tự nhiên --fps-sec giây (mặc định 60).
  3. N lượt đo trễ: ngồi chuẩn; nghe bíp + thấy "NGỒI SAI" thì cúi đầu/gù ngay và GIỮ đến khi có lời nhắc;
     thấy "NGỒI THẲNG" thì ngồi lại chuẩn. Lượt sau bắt đầu sau vài giây ngẫu nhiên.

Đo gì:
  - FPS toàn luồng = số vòng lặp engine mỗi giây (đọc camera + MediaPipe + model + bộ lọc + vẽ), lấy từ thời điểm
    on_frame giống giao diện Qt. Báo trung bình, p5 (FPS thấp), và p95 khoảng cách giữa hai khung (ms).
  - Trễ cảnh báo = từ lúc phát tín hiệu "NGỒI SAI" đến lúc Notifier nhận ALERT_STARTED (ngay trước khi hiện toast/bíp).
    Tách thành: tín hiệu -> trạng thái BAD đầu tiên (phản xạ người + nhận diện + median/hysteresis) và
    BAD -> cảnh báo (debounce alert_sec của app). Thời gian phản xạ của người nằm trong phần đầu, ghi rõ khi báo cáo.
  - cooldown_sec đặt 0 trong bản cấu hình tạm của lượt đo để lượt nào cũng có thông báo; alert_sec/clear_sec giữ như app.

Đầu ra trong --out: frames.csv, states.csv, trials.csv, summary.json, summary.md, events.jsonl, perf_config.json.
"""
import argparse
import csv
import json
import os
import platform
import random
import shutil
import sys
import threading
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from engine import EngineListener, EngineOptions, PostureEngine  # noqa: E402
from notifier import Notifier  # noqa: E402


class PerfRecorder(EngineListener):
    """Ghi thời điểm (perf_counter) mỗi khung, mỗi trạng thái và mỗi cảnh báo. Callback chạy trong luồng engine."""

    def __init__(self):
        self.lock = threading.Lock()
        self.frames, self.states, self.alerts, self.errors = [], [], [], []
        self.finished = None

    def on_frame(self, frame):
        with self.lock:
            self.frames.append(time.perf_counter())

    def on_state(self, s):
        with self.lock:
            self.states.append((time.perf_counter(), s.get("state"), bool(s.get("calibrating")), s.get("pBad")))

    def on_alert(self, ev):
        with self.lock:
            self.alerts.append((time.perf_counter(), ev.get("eventType"), ev.get("alertType"), bool(ev.get("notify"))))

    def on_error(self, message):
        self.errors.append(message)
        print("LỖI:", message)

    def on_finished(self, reason, stats):
        self.finished = reason

    def last_state(self):
        with self.lock:
            return self.states[-1] if self.states else None


class RecordingNotifier:
    """Bọc Notifier thật: ghi thời điểm nhận sự kiện có notify rồi chuyển tiếp (toast/bíp vẫn hiện như app)."""

    def __init__(self, inner):
        self.inner = inner
        self.seen = []

    def __call__(self, ev):
        if ev.get("notify"):
            self.seen.append((time.perf_counter(), ev.get("eventType"), ev.get("alertType")))
        return self.inner(ev)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def pct(a, q):
    return float(np.percentile(a, q)) if len(a) else None


def fps_stats(frame_times, t0=None, t1=None):
    t = np.asarray([x for x in frame_times if (t0 is None or x >= t0) and (t1 is None or x <= t1)], float)
    if len(t) < 3:
        return dict(n_frames=int(len(t)))
    dt = np.diff(t)
    per_sec = 1.0 / dt
    return dict(n_frames=int(len(t)), seconds=float(t[-1] - t[0]), fps_mean=float((len(t) - 1) / (t[-1] - t[0])),
                fps_p5=pct(per_sec, 5), fps_median=pct(per_sec, 50),
                frame_ms_p50=pct(dt * 1000, 50), frame_ms_p95=pct(dt * 1000, 95), frame_ms_max=float(dt.max() * 1000))


def latency_stats(trials):
    ok = [t for t in trials if t.get("alert_s") is not None]
    out = dict(n_trials=len(trials), n_alerted=len(ok))
    for k in ("alert_s", "cue_to_bad_s", "bad_to_alert_s"):
        v = [t[k] for t in ok if t.get(k) is not None]
        out[k] = dict(p50=pct(v, 50), p95=pct(v, 95), max=float(max(v)) if v else None, n=len(v))
    return out


def beep(times=1):
    for _ in range(times):
        try:
            import winsound
            winsound.Beep(1200, 250)
        except Exception:
            print("\a", end="", flush=True)
        time.sleep(0.1)


def wait_for(cond, timeout, step=0.05):
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        if cond():
            return True
        time.sleep(step)
    return False


def run_trial(rec, notif, k, n, args):
    """Một lượt: chờ GOOD ổn định -> tín hiệu NGỒI SAI -> chờ ALERT_STARTED -> tín hiệu NGỒI THẲNG -> chờ GOOD."""
    print(f"\n--- Lượt {k}/{n}: ngồi CHUẨN và giữ yên ---")
    good_since = [None]

    def stable_good():
        s = rec.last_state()
        if s and s[1] == "GOOD" and not s[2]:
            good_since[0] = good_since[0] or time.perf_counter()
            return time.perf_counter() - good_since[0] >= args.good_hold
        good_since[0] = None
        return False

    if not wait_for(stable_good, args.timeout):
        print("Không thấy trạng thái GOOD ổn định -> bỏ lượt này")
        return dict(trial=k, note="no_stable_good")
    time.sleep(random.uniform(*args.cue_delay))
    n_seen = len(notif.seen)
    with rec.lock:
        n_states = len(rec.states)
    beep(1)
    t_cue = time.perf_counter()
    print(">>> NGỒI SAI: cúi đầu / gù lưng NGAY và giữ đến khi có lời nhắc <<<", flush=True)
    got = wait_for(lambda: any(e[1] == "ALERT_STARTED" for e in notif.seen[n_seen:]), args.timeout)
    t_alert = next((e[0] for e in notif.seen[n_seen:] if e[1] == "ALERT_STARTED"), None) if got else None
    with rec.lock:
        t_bad = next((s[0] for s in rec.states[n_states:] if s[1] == "BAD" and s[0] >= t_cue), None)
    beep(2)
    print(">>> NGỒI THẲNG lại tư thế chuẩn <<<", flush=True)
    row = dict(trial=k, t_cue=t_cue, t_bad=t_bad, t_alert=t_alert,
               alert_s=None if t_alert is None else t_alert - t_cue,
               cue_to_bad_s=None if t_bad is None else t_bad - t_cue,
               bad_to_alert_s=None if (t_alert is None or t_bad is None) else t_alert - t_bad,
               note="" if got else "timeout")
    print(f"Lượt {k}: " + (f"lời nhắc sau {row['alert_s']:.2f} s" if got else f"không có lời nhắc trong {args.timeout:.0f} s"))
    time.sleep(args.recover)
    return row


def write_csv(path, rows, cols):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def make_config(src, dst):
    cfg = json.load(open(src, encoding="utf-8")) if os.path.exists(src) else {}
    cfg.update(cooldown_sec=0, api_base_url=None, api_token=None)
    json.dump(cfg, open(dst, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    return cfg


def summarize(out, rec, notif, trials, t_fps0, t_fps1, args, cfg):
    fps_all = fps_stats(rec.frames)
    fps_work = fps_stats(rec.frames, t_fps0, t_fps1) if t_fps0 else {}
    lat = latency_stats(trials)
    import onnxruntime
    summary = dict(created=time.strftime("%Y-%m-%dT%H:%M:%S%z"), args=vars(args), machine=dict(
        platform=platform.platform(), processor=platform.processor(), cpu_count=os.cpu_count(), python=platform.python_version(),
        onnxruntime=onnxruntime.__version__), app_config=dict(alert_sec=cfg.get("alert_sec"), clear_sec=cfg.get("clear_sec"),
        p_bad_hysteresis=cfg.get("p_bad_hysteresis"), cooldown_sec_during_test=0),
        fps_whole_run=fps_all, fps_work_phase=fps_work, latency=lat, finished=rec.finished, errors=rec.errors)
    json.dump(summary, open(os.path.join(out, "summary.json"), "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    f = lambda v, d=2: "-" if v is None else f"{v:.{d}f}"
    fw = fps_work or fps_all
    md = ["# Kết quả đo NC-10 (máy thật, webcam)", "",
          f"- Máy: {summary['machine']['platform']}, {summary['machine']['processor']}, {os.cpu_count()} luồng CPU",
          f"- Camera: hông `{args.side}`, trước `{args.front}`; alert_sec = {cfg.get('alert_sec')} s (giữ như app), cooldown tạm = 0", "",
          "| Chỉ số | Giá trị |", "|---|---|",
          f"| FPS toàn luồng, giai đoạn làm việc ({f(fw.get('seconds'), 0)} s) | TB {f(fw.get('fps_mean'), 1)}; p5 {f(fw.get('fps_p5'), 1)} |",
          f"| Khoảng giữa hai khung p50 / p95 / max (ms) | {f(fw.get('frame_ms_p50'), 0)} / {f(fw.get('frame_ms_p95'), 0)} / {f(fw.get('frame_ms_max'), 0)} |",
          f"| Số lượt có lời nhắc | {lat['n_alerted']}/{lat['n_trials']} |",
          f"| Tín hiệu → lời nhắc p50 / p95 / max (s) | {f(lat['alert_s']['p50'])} / {f(lat['alert_s']['p95'])} / {f(lat['alert_s']['max'])} |",
          f"| Tín hiệu → trạng thái BAD p50 / p95 (s) | {f(lat['cue_to_bad_s']['p50'])} / {f(lat['cue_to_bad_s']['p95'])} |",
          f"| BAD → lời nhắc p50 / p95 (s) | {f(lat['bad_to_alert_s']['p50'])} / {f(lat['bad_to_alert_s']['p95'])} |", "",
          "Ghi chú: \"tín hiệu → BAD\" gồm cả thời gian phản xạ của người đổi tư thế. \"BAD → lời nhắc\" chủ yếu là debounce alert_sec có chủ đích.",
          f"Với {lat['n_trials']} lượt, p95 gần bằng giá trị lớn nhất; cần nhiều lượt hơn nếu muốn p95 ổn định."]
    open(os.path.join(out, "summary.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")
    print("\n" + "\n".join(md))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--side", default="1", help="chỉ số camera hông (như app)")
    ap.add_argument("--front", default="0", help="chỉ số camera trước, -1 = không dùng")
    ap.add_argument("--trials", type=int, default=10)
    ap.add_argument("--fps-sec", type=float, default=60.0)
    ap.add_argument("--timeout", type=float, default=40.0, help="giây chờ tối đa mỗi bước")
    ap.add_argument("--good-hold", type=float, default=3.0, help="GOOD ổn định bao lâu mới phát tín hiệu")
    ap.add_argument("--cue-delay", type=float, nargs=2, default=(2.0, 6.0), help="trễ ngẫu nhiên trước tín hiệu (s)")
    ap.add_argument("--recover", type=float, default=6.0, help="giây chờ sau tín hiệu NGỒI THẲNG")
    ap.add_argument("--config", default=os.path.join(HERE, "app_config.json"))
    ap.add_argument("--out", default=os.path.join(HERE, "out", time.strftime("perf_%Y%m%d_%H%M%S")))
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args(argv)
    random.seed(args.seed)
    os.makedirs(args.out, exist_ok=True)
    cfg_path = os.path.join(args.out, "perf_config.json")
    cfg = make_config(args.config, cfg_path)
    model_cfg_src = os.path.join(HERE, "posture_config.json")
    if os.path.exists(model_cfg_src):
        shutil.copy(model_cfg_src, os.path.join(args.out, "posture_config.json"))
    opts = EngineOptions(side=args.side, front=args.front, config=cfg_path, events=os.path.join(args.out, "events.jsonl"),
                         metrics_out=os.path.join(args.out, "metrics.jsonl"), outbox=os.path.join(args.out, "outbox.db"),
                         send=False)
    rec = PerfRecorder()
    eng = PostureEngine(opts, notifier=None, listener=rec)
    notif = eng.notifier = RecordingNotifier(eng.notifier if eng.notifier is not None else Notifier(eng.cfg))
    eng.want_frames = True                          # như giao diện Qt: mỗi vòng lặp phát on_frame
    eng.start()
    trials, t_fps0 = [], None
    try:
        print("Hiệu chỉnh: ngồi chuẩn, tựa lưng, nhìn giữa màn hình ...")
        if not wait_for(lambda: (s := rec.last_state()) is not None and not s[2] and s[1] in ("GOOD", "BAD"),
                        120, 0.2):
            raise SystemExit("Không hiệu chỉnh xong trong 120 s (xem lỗi phía trên).")
        beep(1)
        print(f"Đã hiệu chỉnh. Đo FPS: làm việc tự nhiên {args.fps_sec:.0f} s ...")
        t_fps0 = time.perf_counter(); time.sleep(args.fps_sec); t_fps1 = time.perf_counter()
        for k in range(1, args.trials + 1):
            if not eng.running:
                break
            trials.append(run_trial(rec, notif, k, args.trials, args))
    except KeyboardInterrupt:
        print("\nDừng theo yêu cầu.")
    finally:
        t_fps1 = locals().get("t_fps1")
        eng.stop(); eng.join(10)
    t0 = rec.frames[0] if rec.frames else time.perf_counter()
    write_csv(os.path.join(args.out, "frames.csv"), [dict(t=x - t0) for x in rec.frames], ["t"])
    write_csv(os.path.join(args.out, "states.csv"), [dict(t=s[0] - t0, state=s[1], calibrating=s[2], p_bad=s[3]) for s in rec.states],
              ["t", "state", "calibrating", "p_bad"])
    write_csv(os.path.join(args.out, "trials.csv"),
              [{**r, **{k: (r[k] - t0 if r.get(k) is not None else None) for k in ("t_cue", "t_bad", "t_alert")}} for r in trials],
              ["trial", "t_cue", "t_bad", "t_alert", "alert_s", "cue_to_bad_s", "bad_to_alert_s", "note"])
    summarize(args.out, rec, notif, trials, t_fps0, t_fps1, args, cfg)
    print(f"\nĐã lưu kết quả ở {args.out}")
    return trials


if __name__ == "__main__":
    main()
