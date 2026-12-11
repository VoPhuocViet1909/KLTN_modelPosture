"""Run offscreen without cameras; optionally pass a screenshot output directory."""
import os
from pathlib import Path
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtTest import QTest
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
    illustration = window.illustration
    assert illustration.isVisible() and illustration.reference.isVisible()
    assert not illustration.example.isVisible() and not illustration.choice.isVisible()
    if output:
        window.grab().save(str(output / 'desktop-status.png'))
    window.set_state(dict(state="BAD", neck="BAD", postureClass="FORWARD_HEAD", frontSkipped=True))
    assert "Đầu đang đưa ra trước" in window.hint.text()
    assert "Thu nhẹ cằm, đưa đầu về trên vai" in window.hint.text()
    assert window.front_note.isVisible()
    assert illustration.example.pose == "FORWARD_HEAD" and illustration.reference.pose == "GOOD"
    assert "Đầu đang đưa ra trước" in illustration.example.accessibleName()
    assert not illustration.choice.isVisible()
    if output:
        app.processEvents()
        window.grab().save(str(output / "desktop-3d-forward-head.png"))

    for code in ("SLOUCH", "LEAN_FORWARD", "LEAN_BACKWARD", "NECK_EXTENSION"):
        window.set_state(dict(state="BAD", neck="BAD", postureClass=code, frontSkipped=True))
        assert illustration.example.pose == code and not illustration.example.front
        if output:
            app.processEvents()
            window.grab().save(str(output / f"desktop-3d-{code.lower()}.png"))

    multiple = dict(state="BAD", neck="BAD", postureClass="SLOUCH", tilt="CANH BAO", distance="BAD")
    window.set_state(multiple)
    assert all(issue in window.hint.text() for issue in ("Gù lưng", "Lệch vai", "quá gần"))
    assert not window.front_note.isVisible()
    assert illustration.choice.isVisible() and illustration.choice.count() == 3
    illustration.choice.setCurrentIndex(illustration.choice.findData("SHOULDER"))
    assert illustration.example.pose == "SHOULDER" and illustration.example.front
    window.set_state(dict(multiple, sittingSec=30))
    assert illustration.choice.currentData() == "SHOULDER"
    if output:
        app.processEvents()
        window.grab().save(str(output / "desktop-3d-shoulder.png"))
    illustration.choice.setCurrentIndex(illustration.choice.findData("TOO_CLOSE"))
    assert illustration.example.pose == "TOO_CLOSE" and illustration.reference.show_distance
    if output:
        app.processEvents()
        window.grab().save(str(output / "desktop-3d-distance.png"))
    window.resize(400, 400)
    QTest.qWait(30)
    assert scroll.horizontalScrollBar().maximum() == 0
    assert illustration.example.width() >= 110 and illustration.reference.width() >= 110
    window.resize(560, 760)
    window.set_state(dict(multiple, frontSkipped=True))
    assert illustration.example.pose == "SLOUCH" and not illustration.choice.isVisible()
    window.set_state(dict(state="BAD", neck="BAD", frontSkipped=True))
    assert "Chưa xác định được kiểu sai" in window.hint.text() and not illustration.isVisible()
    window.set_state(dict(state="BAD", neck="GOOD", tilt="BAD"))
    assert "Lệch vai" in window.hint.text() and "Chưa xác định" not in window.hint.text()
    window.show_notice("SHOULDER_TILT", "Lệch vai", "Thả lỏng vai")
    window.set_state(dict(state="GOOD", frontSkipped=True))
    assert not window.hint.text() and not window.banner.isVisible() and window.front_note.isVisible()
    assert illustration.isVisible() and not illustration.example.isVisible()
    active = dict(state="BAD", neck="CANH BAO", postureClass="SLOUCH", consistentClass="SLOUCH",
                  tilt="CANH BAO", sittingSec=255, distanceCm=60,
                  reminderNumbers={"NECK_TRUNK": 2, "SHOULDER_TILT": 1})
    window.set_state(active)
    window.show_notice("SHOULDER_TILT", "Lệch vai", "Thả lỏng vai")
    assert window.primary_alert.title.text() == "Gù lưng · Nhắc lần 2"
    assert "Lệch vai" in window.hint.text() and window.banner.isHidden()
    window.resize(860, 660)
    app.processEvents()
    assert window.illustration.mapToGlobal(window.illustration.rect().topLeft()).x() > window.sit.mapToGlobal(window.sit.rect().topRight()).x()
    if output:
        window.grab().save(str(output / "desktop-monitor-wide.png"))
    window.resize(400, 660)
    window.set_account("ten-tai-khoan-dai@example.com")
    window.hide()
    window.show()
    app.processEvents()
    QTest.qWait(35)
    assert window.primary_alert.isVisible() and scroll.horizontalScrollBar().maximum() == 0
    scroll.ensureWidgetVisible(window.btn_logout)
    app.processEvents()
    assert scroll.viewport().rect().contains(window.btn_logout.mapTo(scroll.viewport(), window.btn_logout.rect().center()))
    scroll.verticalScrollBar().setValue(0)
    if output:
        window.grab().save(str(output / "two-active-alerts.png"))
    window.set_state(dict(active, tilt="GOOD", reminderNumbers={"NECK_TRUNK": 2}))
    assert window.hint.text() == "" and "lần 2" in window.primary_alert.title.text()
    if output:
        app.processEvents()
        window.grab().save(str(output / "shoulder-resolved.png"))
    window.set_state(dict(active, consistentClass=None, reminderNumbers={"NECK_TRUNK": 3, "SHOULDER_TILT": 1}))
    assert window.primary_alert.title.text() == "Cổ và lưng · Nhắc lần 3"
    assert "Hiện tại: gù lưng" in window.primary_alert.body.text()
    window.set_state(dict(active, neck="GOOD", postureClass=None, reminderNumbers={"SHOULDER_TILT": 1}))
    assert "Lệch vai" in window.primary_alert.title.text()
    window.set_state(dict(active, reminderNumbers={"NECK_TRUNK": 1, "SHOULDER_TILT": 1}))
    assert window.primary_group == "SHOULDER_TILT", "Stable priority on ties"
    window.set_state(dict(state="GOOD"))
    assert window.primary_alert.isHidden()
    window.resize(560, 760)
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
        assert window.hint.text() and not illustration.isVisible()
        if output:
            QTest.qWait(700)
            window.grab().save(str(output / f'desktop-{state.lower()}.png'))
    window.hide()
    # Destroy widgets while QApplication is still alive, before Python teardown.
    dialog.deleteLater()
    settings.deleteLater()
    window.deleteLater()
    app.shutdown()          # giống app.py: flush DeferredDelete bằng sendPostedEvents làm PySide6 6.12 sập tiến trình (exit 127)
    print('PASS: resizable window, matching posture illustrations, issue selection, camera and settings UI')


if __name__ == '__main__':
    main()
