"""Phép tính, lưu hồ sơ và vòng lặp cảnh báo bằng ảnh/landmark mô phỏng."""
from datetime import datetime
import json
import math
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import engine
from distance import EYE_SIZES_MM, EyeDistance
from distance_ruler import DistanceRuler, RulerProfiles, valid_cm, verified_camera
from fake_pose import front_landmarks, make_blank_video, side_landmarks, write_config
from test_engine import QuietNotifier, Rec


WIDTH = 640
CAMERA = ("vendor", "product", "serial-1", "0", "usb-port-1")
FRAME = np.full((480, WIDTH, 3), 30, dtype=np.uint8)


def size_px(distance_cm, kind="iris", width=WIDTH):
    return EyeDistance("", use_face=False).default_focal(width) * EYE_SIZES_MM[kind] / (distance_cm * 10)


def fit_ruler(ruler, cm=60, kind="iris"):
    ruler.command("start", cm)
    for frame in range(31):
        ruler.sample(frame / 10, size_px(50, kind), kind, WIDTH)
        if ruler.phase == "result":
            break
    assert ruler.phase == "result"


def test_one_fit_and_method_fallback():
    eye = EyeDistance("", use_face=False)
    eye.calibrate([size_px(50)] * 12, ["iris"] * 12, known_cm=60)
    assert eye.to_cm(size_px(50), "iris", WIDTH) == pytest.approx(60)
    assert eye.to_cm(size_px(40), "iris", WIDTH) == pytest.approx(48)
    assert eye.to_cm(size_px(40, "ipd"), "ipd", WIDTH) == pytest.approx(40)
    assert not valid_cm(float("nan")) and not valid_cm(19) and not valid_cm(151)


def test_fit_persists_only_for_matching_owner_camera_and_geometry(tmp_path):
    path = tmp_path / "ruler.db"
    eye = EyeDistance("", use_face=False)
    profiles = RulerProfiles(path, ("server", "person-1", "home"))
    ruler = DistanceRuler(eye, profiles, CAMERA, "V4L2")
    ruler.on_geometry(FRAME, 42, 0)
    fit_ruler(ruler)
    assert not path.exists()
    ruler.sample(4, size_px(60), "iris", WIDTH)
    assert ruler.preview == pytest.approx(72)
    ruler.sample(4, size_px(60, "ipd"), "ipd", WIDTH)
    assert ruler.preview is None
    assert ruler.command("save")
    assert eye.to_cm(size_px(40), "iris", WIDTH) == pytest.approx(48)
    rerun = DistanceRuler(EyeDistance("", use_face=False), profiles, CAMERA, "V4L2")
    rerun.on_geometry(FRAME, 42, 0)
    assert rerun.eye.ruler_fit == eye.ruler_fit
    alternate = RulerProfiles(path, ("server", "person-2", "home"))
    assert alternate.load(CAMERA, ruler.geometry) is None
    assert RulerProfiles(path, ("server", "person-1", "office")).load(CAMERA, ruler.geometry) is None
    swapped = (*CAMERA[:2], "another-serial", *CAMERA[3:])
    assert verified_camera((CAMERA, (1, 2)), (swapped, (3, 2)), "V4L2") is None
    assert verified_camera((CAMERA, (1, 2)), (CAMERA, (1, 2)), "MSMF") is None
    assert verified_camera((CAMERA, (1, 2)), (CAMERA, (1, 2)), "V4L2") == CAMERA
    assert profiles.load(swapped, ruler.geometry) is None
    assert profiles.load(None, ruler.geometry) is None
    rerun.on_geometry(FRAME, 42, 1)
    assert rerun.eye.ruler_fit is None
    rerun.on_geometry(FRAME[:, :320], 42, 0)
    assert rerun.eye.ruler_fit is None
    rerun.on_geometry(FRAME, 42, 0)
    assert rerun.eye.ruler_fit == eye.ruler_fit
    defaults = DistanceRuler(EyeDistance("", use_face=False), profiles, CAMERA, "V4L2", default=True)
    defaults.on_geometry(FRAME, 42, 0)
    assert profiles.load(CAMERA, ruler.geometry) is None
    assert defaults.eye.to_cm(size_px(40), "iris", WIDTH) == pytest.approx(40)


def test_cancel_and_failed_remeasurement_keep_previous_fit(tmp_path):
    eye = EyeDistance("", use_face=False)
    path = tmp_path / "ruler.db"
    profiles = RulerProfiles(path, ("local",))
    ruler = DistanceRuler(eye, profiles, CAMERA, "V4L2")
    ruler.on_geometry(FRAME, 42, 0)
    fit_ruler(ruler, kind="ipd")
    assert ruler.command("save")
    old_fit = eye.ruler_fit
    fit_ruler(ruler, cm=65)
    ruler.command("cancel")
    assert eye.ruler_fit == profiles.load(CAMERA, ruler.geometry) == old_fit
    ruler.command("start", 70)
    for n in range(31):
        ruler.sample(n / 10, math.nan, None, WIDTH)
    assert ruler.phase == "failed" and "Chưa thấy rõ mắt" in ruler.note
    assert not ruler.command("save")
    assert eye.ruler_fit == profiles.load(CAMERA, ruler.geometry) == old_fit
    ruler.command("start", 70)
    for n in range(30):
        kind = "iris" if n >= 24 else None
        ruler.sample(n / 10, size_px(50) if kind else math.nan, kind, WIDTH)
    assert ruler.phase == "failed" and "Chưa đủ mẫu" in ruler.note
    assert eye.ruler_fit == old_fit
    fit_ruler(ruler, cm=61, kind="ipd")
    assert ruler.command("save")
    assert eye.to_cm(size_px(50, "ipd"), "ipd", WIDTH) == pytest.approx(61)


def test_unverified_camera_fit_stays_in_open_capture(tmp_path):
    path = tmp_path / "ruler.db"
    profiles = RulerProfiles(path, ("local",))
    ruler = DistanceRuler(EyeDistance("", use_face=False), profiles, None, "DSHOW")
    ruler.on_geometry(FRAME, 42, 0)
    fit_ruler(ruler)
    assert ruler.command("save")
    assert ruler.eye.to_cm(size_px(50), "iris", WIDTH) == pytest.approx(60)
    assert not path.exists()
    new_capture = DistanceRuler(EyeDistance("", use_face=False), profiles, None, "DSHOW")
    new_capture.on_geometry(FRAME, 42, 0)
    assert new_capture.eye.to_cm(size_px(50), "iris", WIDTH) == pytest.approx(50)


def test_engine_uses_corrected_cm_for_posture_gate_display_and_hysteresis(tmp_path, monkeypatch):
    side, front = (str(tmp_path / f"{role}.avi") for role in ("side", "front"))
    make_blank_video(side, seconds=22)
    make_blank_video(front, seconds=22, size=(640, 480))
    class Pose:
        det = None
        def __init__(self, _path): pass
        def __call__(self, frame, _ts):
            return (front_landmarks(), None) if frame.shape[1] == WIDTH else side_landmarks(0)

    class SyntheticEyes(EyeDistance):
        def __init__(self, path, hfov_deg=63, use_face=False):
            super().__init__(path, hfov_deg, use_face=False)

        def measure(self, frame, ts, pose_L=None):
            # Raw 47 cm would fail the posture check. Forward movement later crosses 50,
            # the band holds the alert, and only >55 clears after a sustained period.
            if ts >= 18000:
                return size_px(70, "ipd"), "ipd"
            raw_cm = 47 if ts < 9000 else 39 if ts < 12000 else 42 if ts < 15000 else 46
            return size_px(raw_cm), "iris"

    monkeypatch.setattr(engine, "PoseDetector", Pose)
    monkeypatch.setattr(engine, "EyeDistance", SyntheticEyes)

    timed_states = []

    class Listener(Rec):
        def on_state(self, state):
            super().on_state(state)
            timed_states.append((worker.now, state))

        def on_ruler(self, status):
            phase = status["phase"]
            if phase == "ready":
                worker.request_distance_ruler("start", 60)
            if phase == "result":
                worker.request_distance_ruler("save")

    opts = engine.EngineOptions(side_video=side, front_video=front, no_face=True, send=False,
        config=write_config(str(tmp_path / "cfg.json"), distance_on_cm=50, distance_off_cm=55),
        events=str(tmp_path / "events.jsonl"), metrics_out=str(tmp_path / "metrics.jsonl"),
        distance_choice="ruler", distance_profiles=RulerProfiles(tmp_path / "fit.db", ("local",)))
    listener = Listener()
    worker = engine.PostureEngine(opts, notifier=QuietNotifier(), listener=listener)
    worker.STATE_EVERY = 0
    assert worker.run() == "video_end"
    events = [json.loads(line) for line in Path(opts.events).read_text().splitlines()]
    calibrated = next(event for event in events if event["eventType"] == "CALIBRATED")
    assert calibrated["distanceCm"] == pytest.approx(60)
    assert not any(event["eventType"] == "CALIBRATION_FAILED" for event in events)
    started, resolved = [event for event in events if event.get("alertType") == "TOO_CLOSE"]
    assert started["eventType"] == "ALERT_STARTED" and started["snapshot"]["distanceCm"] == pytest.approx(49.8, abs=.1)
    onset = datetime.fromisoformat(started["ts"]) - datetime.fromisoformat(started["startedAt"])
    assert onset.total_seconds() >= 1
    assert resolved["eventType"] == "ALERT_RESOLVED" and resolved["reason"] == "CORRECTED"
    recovery = datetime.fromisoformat(resolved["ts"]) - datetime.fromisoformat(resolved["endedAt"])
    assert recovery.total_seconds() >= 1
    assert resolved["durationSec"] >= 6
    assert resolved["snapshot"]["distanceCm"] > 55
    assert any(state.get("distanceCm") is not None
               and round(state["distanceCm"], 1) == started["snapshot"]["distanceCm"]
               and state["state"] == "BAD" for state in listener.states)
    distances_after_switch = [state["distanceCm"] for now, state in timed_states
                              if 18.15 <= now < 19 and state.get("distanceCm") is not None]
    assert distances_after_switch and all(cm == pytest.approx(70) for cm in distances_after_switch)
