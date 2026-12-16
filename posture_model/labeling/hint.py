"""Gợi ý của máy cho người chấm (tùy chọn, `--hint predictions.csv` do training/a2_eval/evaluate.py sinh).

Không phụ thuộc Qt. Khớp theo (tên file video, t_start) giống pipeline.attach_labels."""
import csv
import json
import os
from datetime import datetime

NO_HINT = "Máy: –"
_COLS = (("transformer", "Transformer"), ("rf", "RF"), ("rule", "Luật góc"))
_MISSING = {"", "NO_POSE"}


class HintFileError(Exception):
    pass


def load_hints(path):
    """Trả {(video, round(t_start,3)): {"transformer","rf","rule"}}. Lỗi file -> HintFileError."""
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            need = {"video", "t_start"} | {c for c, _ in _COLS}
            if not reader.fieldnames or not need <= set(reader.fieldnames):
                raise HintFileError(f"{path}: thiếu cột {sorted(need - set(reader.fieldnames or []))}")
            hints = {}
            for r in reader:
                try:
                    key = (r["video"], round(float(r["t_start"]), 3))
                except (TypeError, ValueError):
                    continue
                hints[key] = {c: (r.get(c) or "").strip() for c, _ in _COLS}
            return hints
    except OSError as e:
        raise HintFileError(f"Không đọc được file gợi ý {path}: {e}") from e


def format_hint(hints, video, t_start):
    """'Máy: Transformer = X | RF = Y | Luật góc = Z'; đoạn thiếu -> 'Máy: –'."""
    h = hints.get((video, round(float(t_start), 3)))
    if not h:
        return NO_HINT
    parts = [f"{name} = {h[c]}" for c, name in _COLS if h[c] not in _MISSING]
    return "Máy: " + " | ".join(parts) if parts else NO_HINT


def write_meta(out_csv, rater, hint_file):
    """Ghi <out>.meta.json: người chấm có được xem gợi ý (chỉ gọi khi có --hint)."""
    path = out_csv + ".meta.json"
    meta = {"rater": rater, "hint_file": os.path.abspath(hint_file), "hint_shown": True,
            "started_at": datetime.now().isoformat(timespec="seconds")}
    if os.path.exists(path):                       # chấm tiếp: giữ started_at lần đầu
        try:
            with open(path, encoding="utf-8") as f:
                meta["started_at"] = json.load(f).get("started_at", meta["started_at"])
        except (OSError, ValueError):
            pass
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    return path
