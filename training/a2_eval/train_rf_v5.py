"""Train Random Forest v5 tại máy từ `dataset_windows_v5.npz` (Output notebook v5) để so sánh với Transformer v5 và luật góc.

Giống notebook v5 (Phần 5): HAI rừng 300 cây, class_weight="balanced", random_state=0, 24 thống kê (mean/std/min/max).
LOSO đúng cách notebook: chỉ test người thật; train bỏ người đang test VÀ mọi cửa sổ tổng hợp lấy nguồn từ người đó.
Đối chiếu LOSO với `loso_random_forest` trong posture_config.json v5; lệch quá --tol thì DỪNG, không ghi model
(trừ khi có --export-anyway). Model cuối fit trên toàn bộ cửa sổ (thật + tổng hợp), như model Transformer cuối.

  python train_rf_v5.py --npz D:\\KLTN\\ChayKaggle\\posture_model_v5\\dataset_windows_v5.npz [--out models] [--tol 0.02]
Đầu ra: models/posture_rf_v5.joblib, models/posture_rf_v5.meta.json, models/loso_rf_v5_local.json (không commit).
Dùng: python evaluate.py --rf models/posture_rf_v5.joblib ... (mặc định đã là file này).
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
from sklearn.metrics import confusion_matrix

import common as C
from train_rf_v4 import KEYS, N_TREES, SEED, cls_scores, compare_loso, fit_pair, scores


def loso_v5(X, y, c, g, s, n_classes):
    """Như hàm loso() của notebook v5: fold theo người thật, bỏ cửa sổ tổng hợp sinh từ người test."""
    real = sorted({str(p) for p, q in zip(g, s) if p == q})
    res, cm = {}, np.zeros((n_classes, n_classes), int)
    for p in real:
        te = g == p
        tr = (g != p) & (s != p)
        if len(np.unique(y[tr])) < 2:
            print("Bỏ fold", p, "(train chỉ có 1 lớp)")
            continue
        rf_bad, rf_cls = fit_pair(X[tr], y[tr], c[tr])
        St = C.win_stats(X[te])
        ch = rf_cls.predict(St)
        res[p] = {**scores(y[te], rf_bad.predict(St)), **cls_scores(c[te], ch)}
        ok = c[te] >= 0
        cm += confusion_matrix(c[te][ok], ch[ok], labels=range(n_classes))
        print(f"{p}: " + " ".join(f"{k}={res[p][k]:.4f}" for k in KEYS), flush=True)
    return res, cm


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--npz", required=True, help="dataset_windows_v5.npz trong posture_model_v5.zip của Kaggle")
    ap.add_argument("--config", default=str(C.MODEL_CFG_PATH), help="posture_config.json v5 để đối chiếu LOSO")
    ap.add_argument("--out", default=str(C.HERE / "models"))
    ap.add_argument("--tol", type=float, default=0.02)
    ap.add_argument("--export-anyway", action="store_true", help="vẫn ghi model dù LOSO lệch (chỉ để điều tra)")
    ap.add_argument("--skip-loso", action="store_true", help="bỏ LOSO (chỉ dùng khi đã đối chiếu trước đó)")
    a = ap.parse_args(argv)

    cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
    z = np.load(a.npz, allow_pickle=False)
    X, y, c, g, s = z["X"], z["Y"], z["C"], z["G"].astype(str), z["S"].astype(str)
    classes = [str(v) for v in z["classes"]]
    assert classes == cfg["classes"], "thứ tự lớp trong NPZ khác posture_config.json"
    assert X.shape[1:] == (cfg["window"], len(C.FEATURES)), f"NPZ {X.shape} khác cửa sổ {cfg['window']}×{len(C.FEATURES)}"
    syn = g != s
    print(f"{len(y)} cửa sổ ({(~syn).sum()} thật, {syn.sum()} tổng hợp) | người {sorted(set(g))} | BAD {y.mean():.1%}")

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    worst, rows = None, []
    if not a.skip_loso:
        res, cm = loso_v5(X, y, c, g, s, len(classes))
        rows, worst = compare_loso(res, cfg["loso_random_forest"])
        print("\n| người | chỉ số | local | config | |lệch| |\n|---|---|---|---|---|")
        for p, k, v, r, d in rows:
            print(f"| {p} | {k} | {v:.4f} | {r:.4f} | {d:.4f} |")
        print(f"Lệch lớn nhất: {worst:.4f} (ngưỡng {a.tol})")
        (out / "loso_rf_v5_local.json").write_text(json.dumps(
            dict(loso=res, confusion=cm.tolist(), compare=[dict(person=p, key=k, local=v, config=r, abs_diff=d) for p, k, v, r, d in rows],
                 worst_abs_diff=worst), indent=2, ensure_ascii=False), encoding="utf-8")
        if worst > a.tol and not a.export_anyway:
            print("\nDỪNG: LOSO không khớp posture_config.json v5, không ghi model. Báo lại, không sửa code cho khớp.")
            return 2

    rf_bad, rf_cls = fit_pair(X, y, c)
    import joblib
    model_path = out / "posture_rf_v5.joblib"
    joblib.dump(dict(rf_bad=rf_bad, rf_cls=rf_cls, classes=classes, features=C.FEATURES, n_stats=24,
                     stats=["mean", "std", "min", "max"]), model_path)
    meta = dict(
        model_sha256=C.sha256_file(model_path), npz_sha256=C.sha256_file(a.npz),
        posture_config_sha256=C.sha256_file(a.config), onnx_sha256=C.sha256_file(C.ONNX_PATH),
        libraries=C.lib_versions(), features=C.FEATURES, stats_order=["mean", "std", "min", "max"], n_stats=24, classes=classes,
        window=cfg["window"], fps=cfg["fps"], model_version=cfg.get("version"),
        rf=dict(n_estimators=N_TREES, class_weight="balanced", random_state=SEED, forests=["rf_bad (GOOD/BAD)", "rf_cls (6 lớp, y_cls>=0)"]),
        train=dict(n_windows=int(len(y)), n_real=int((~syn).sum()), n_synthetic=int(syn.sum()), people=sorted(set(g)),
                   n_cls_windows=int((c >= 0).sum())),
        loso_worst_abs_diff_vs_config=worst, loso_exported_despite_mismatch=bool(worst is not None and worst > a.tol),
        note="RF fit tại máy từ dataset_windows_v5.npz của Kaggle (không tải model RF từ Kaggle). Không commit.")
    (out / "posture_rf_v5.meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\nĐã ghi", model_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
