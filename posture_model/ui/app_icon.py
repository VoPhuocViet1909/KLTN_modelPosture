"""Icon cửa sổ/taskbar của kltn-desktop (assets/icon/kltn-desktop.ico, sinh bằng scripts/make_icon.py).

Icon khay hệ thống báo trạng thái tư thế vẫn là ui.tray.make_icon, không đổi."""
import os
import sys

from PySide6.QtGui import QIcon

APP_USER_MODEL_ID = "KLTN.kltn-desktop"


def icon_path():
    """Chạy source: posture_model/assets/icon; đóng gói PyInstaller: <_MEIPASS>/assets/icon."""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", "icon", "kltn-desktop.ico")


def app_icon():
    """QIcon của app; QIcon rỗng nếu thiếu file (không làm app dừng)."""
    path = icon_path()
    return QIcon(path) if os.path.isfile(path) else QIcon()


def set_windows_app_id(app_id=APP_USER_MODEL_ID):
    """Windows: gọi TRƯỚC khi tạo QApplication để taskbar nhóm theo app và hiện icon của app thay vì icon Python."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        return True
    except (AttributeError, OSError):
        return False
