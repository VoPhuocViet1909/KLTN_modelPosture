"""Run offscreen without cameras; optionally pass a screenshot output directory."""
import os
from pathlib import Path
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication
from ui.main_window import MainWindow
from ui.camera_setup import CameraSetupDialog
from ui.setup_view import SettingsDialog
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
    dialog = CameraSetupDialog('1', '-1')
    dialog.show()
    app.processEvents()
    assert dialog.side.isVisible() and not dialog.front.isVisible()
    assert not dialog.check.isVisible()
    assert dialog.rect().contains(dialog.next.mapTo(dialog, dialog.next.rect().center()))
    if output:
        dialog.grab().save(str(output / 'desktop-setup.png'))
    dialog.reject()
    settings = SettingsDialog(None, window, share=window.share)
    settings.show()
    app.processEvents()
    assert not settings.server.isVisible()
    settings.server_enabled.click()
    assert settings.server.isVisible()
    settings.tabs.setCurrentIndex(1)
    assert window.share.isVisible() and not settings.media_rtsp.isVisible()
    if output:
        settings.grab().save(str(output / 'desktop-settings.png'))
    settings.reject()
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
    settings.deleteLater()
    window.deleteLater()
    app.shutdown()          # giống app.py: flush DeferredDelete bằng sendPostedEvents làm PySide6 6.12 sập tiến trình (exit 127)
    print('PASS: resizable window, scroll access, state values, human camera choice and duplicate validation')


if __name__ == '__main__':
    main()
