"""Xuất icon kltn-desktop từ assets/icon/kltn-desktop.svg (chạy lại được).

  .venv\\Scripts\\python.exe scripts\\make_icon.py                     # PNG + .ico cho Desktop App
  .venv\\Scripts\\python.exe scripts\\make_icon.py --web ..\\..\\GIT_frontend\\public   # thêm favicon cho Web Dashboard

Dùng QtSvg của PySide6 (đã có trong requirements) để vẽ SVG, Pillow để đóng file .ico đa kích thước.
Mỗi cỡ được vẽ thẳng từ SVG (không thu nhỏ từ ảnh lớn) nên 16px vẫn nét.
"""
import argparse
import io
import os
import shutil
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICON_DIR = os.path.join(ROOT, "assets", "icon")
SVG = os.path.join(ICON_DIR, "kltn-desktop.svg")
DESKTOP_SIZES = (16, 24, 32, 48, 64, 128, 256)
FAVICON_SIZES = (16, 32, 48)


def render(renderer, size, background=None):
    """Vẽ SVG ra ảnh vuông size×size (Pillow RGBA). background: màu nền (apple-touch-icon không nên trong suốt)."""
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent if background is None else background)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    renderer.render(p)
    p.end()
    buf = QByteArray()
    dev = QBuffer(buf)
    dev.open(QIODevice.WriteOnly)
    img.save(dev, "PNG")
    dev.close()
    return Image.open(io.BytesIO(bytes(buf))).convert("RGBA")


def save_ico(images, path):
    """images: {cỡ: ảnh}. Pillow dùng đúng từng ảnh đã vẽ (append_images) thay vì tự thu nhỏ."""
    sizes = sorted(images)
    big = images[sizes[-1]]
    big.save(path, format="ICO", sizes=[(s, s) for s in sizes], append_images=[images[s] for s in sizes[:-1]])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--web", default=None, help="thư mục public của Web Dashboard để ghi favicon")
    a = ap.parse_args(argv)
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    renderer = QSvgRenderer(SVG)
    if not renderer.isValid():
        raise SystemExit(f"SVG không hợp lệ: {SVG}")

    png_dir = os.path.join(ICON_DIR, "png")
    os.makedirs(png_dir, exist_ok=True)
    images = {s: render(renderer, s) for s in DESKTOP_SIZES}
    for s, im in images.items():
        im.save(os.path.join(png_dir, f"kltn-desktop-{s}.png"))
    ico = os.path.join(ICON_DIR, "kltn-desktop.ico")
    save_ico(images, ico)
    print("->", ico)

    if a.web:
        web = os.path.abspath(a.web)
        os.makedirs(web, exist_ok=True)
        save_ico({s: render(renderer, s) for s in FAVICON_SIZES}, os.path.join(web, "favicon.ico"))
        shutil.copyfile(SVG, os.path.join(web, "favicon.svg"))
        render(renderer, 180, background=Qt.white).save(os.path.join(web, "apple-touch-icon.png"))
        for s in (192, 512):
            render(renderer, s).save(os.path.join(web, f"icon-{s}.png"))
        print("->", web, "(favicon.ico, favicon.svg, apple-touch-icon.png, icon-192.png, icon-512.png)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
