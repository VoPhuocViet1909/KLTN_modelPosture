"""Icon kltn-desktop: file .ico đủ cỡ, nạp được khi chạy source và khi đóng gói (sys._MEIPASS)."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PIL import Image  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import app_icon as A  # noqa: E402


def test_ico_has_all_sizes_and_loads():
    QApplication.instance() or QApplication([])
    path = A.icon_path()
    assert path == os.path.join(ROOT, "assets", "icon", "kltn-desktop.ico")
    assert sorted(Image.open(path).info["sizes"]) == [(s, s) for s in (16, 24, 32, 48, 64, 128, 256)]
    assert not A.app_icon().isNull()


def test_frozen_path_uses_meipass(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert A.icon_path() == os.path.join(str(tmp_path), "assets", "icon", "kltn-desktop.ico")
    QApplication.instance() or QApplication([])
    assert A.app_icon().isNull()                      # thiếu file: icon rỗng, app không dừng


def test_spec_names_and_icon():
    spec = open(os.path.join(ROOT, "kltn-desktop.spec"), encoding="utf-8").read()
    assert spec.count("name='kltn-desktop'") == 2
    assert "icon='assets/icon/kltn-desktop.ico'" in spec and "('assets/icon', 'assets/icon')" in spec
