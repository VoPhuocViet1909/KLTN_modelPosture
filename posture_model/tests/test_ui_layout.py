"""Run offscreen without cameras; optionally pass a screenshot output directory."""
import os
from pathlib import Path
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication
from ui.main_window import MainWindow
from ui.setup_view import SetupDialog
from ui.theme import apply_theme


def main():
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if output:
        output.mkdir(parents=True, exist_ok=True)
    window = MainWindow()
    window.show()
    app.processEvents()
    if output:
        window.grab().save(str(output / 'desktop-login.png'))
    window.resize(400, 400)
    app.processEvents()
    scroll = window.centralWidget()
    assert scroll.verticalScrollBar().maximum() > 0, 'Small window must scroll'
    scroll.ensureWidgetVisible(window.btn_setup)
    app.processEvents()
    assert scroll.viewport().rect().contains(window.btn_setup.mapTo(scroll.viewport(), window.btn_setup.rect().center()))
    window.resize(560, 760)
    window.show_status()
    window.set_state(dict(state='GOOD', sittingSec=125, distanceCm=62))
    app.processEvents()
    assert window.sit.text() == '02:05' and window.dist.text() == '62 cm'
    if output:
        window.grab().save(str(output / 'desktop-status.png'))
    window.set_state(dict(state="BAD", neck="BAD", postureClass="FORWARD_HEAD", frontSkipped=True))
    assert "Đầu đang đưa ra trước" in window.hint.text()
    assert "Thu nhẹ cằm, đưa đầu về trên vai" in window.hint.text()
    assert window.front_note.isVisible()
    window.set_state(dict(state="BAD", neck="BAD", postureClass="SLOUCH", tilt="CANH BAO", distance="BAD"))
    assert all(issue in window.hint.text() for issue in ("gù lưng", "Vai đang lệch", "quá gần"))
    assert not window.front_note.isVisible()
    window.set_state(dict(state="BAD", neck="BAD", frontSkipped=True))
    assert "Chưa xác định được kiểu sai" in window.hint.text()
    window.set_state(dict(state="BAD", neck="GOOD", tilt="BAD"))
    assert "Vai đang lệch" in window.hint.text() and "Chưa xác định" not in window.hint.text()
    window.show_notice("SHOULDER_TILT", "Lệch vai", "Thả lỏng vai")
    window.set_state(dict(state="GOOD", frontSkipped=True))
    assert not window.hint.text() and not window.banner.isVisible() and window.front_note.isVisible()
    dialog = SetupDialog('1', '-1', 'http://localhost:8080')
    assert dialog.front.currentText() == 'Không dùng camera trước'
    assert dialog.values()[1] == '-1'
    dialog.front.setCurrentText('0')
    assert dialog.values()[1] == '0'
    dialog.front.setCurrentText('1')
    try:
        dialog.values()
        raise AssertionError('Duplicate camera must be rejected')
    except ValueError:
        pass
    dialog.front.setCurrentText('Không dùng camera trước')
    dialog.show()
    app.processEvents()
    for image in dialog.images:
        assert image.width() >= 200 and image.height() >= 144
    assert dialog.rect().contains(dialog.check.mapTo(dialog, dialog.check.rect().center())), 'Preview action must stay visible'
    if output:
        dialog.grab().save(str(output / 'desktop-setup.png'))
    dialog.reject()
    for state, label in [('UNKNOWN', 'Chưa đủ dữ liệu'), ('CAMERA_LOST', 'Mất kết nối camera')]:
        window.set_state(dict(state=state))
        app.processEvents()
        assert window.badge.text.text() == label
        assert window.hint.text()
        if output:
            from PySide6.QtTest import QTest
            QTest.qWait(700)
            window.grab().save(str(output / f'desktop-{state.lower()}.png'))
    window.hide()
    # Destroy widgets while QApplication is still alive, before Python teardown.
    dialog.deleteLater()
    window.deleteLater()
    app.shutdown()          # giống app.py: flush DeferredDelete bằng sendPostedEvents làm PySide6 6.12 sập tiến trình (exit 127)
    print('PASS: resizable window, scroll access, state values, human camera choice and duplicate validation')


if __name__ == '__main__':
    main()
