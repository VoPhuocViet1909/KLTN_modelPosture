"""Lời nhắc theo nhóm; mã tư thế truyền cho hình minh họa giữ theo mô hình."""

BAD_STATES = {"BAD", "CANH BAO"}
POSTURE_GROUPS = ("NECK_TRUNK", "SHOULDER_TILT", "TOO_CLOSE")
POSTURE_GUIDANCE = {
    "FORWARD_HEAD": ("Đầu đang đưa ra trước", "Thu nhẹ cằm, đưa đầu về trên vai.", "đầu đưa ra trước"),
    "SLOUCH": ("Gù lưng", "Thử ngồi thẳng lại và tựa nhẹ lưng vào ghế.", "gù lưng"),
    "LEAN_FORWARD": ("Đang cúi người về trước", "Đưa thân người về thẳng trên hông.", "cúi người về trước"),
    "LEAN_BACKWARD": ("Đang ngả người ra sau", "Đưa thân người nhẹ về phía trước, về thẳng trên hông.", "ngả người ra sau"),
    "NECK_EXTENSION": ("Đang ngửa cổ", "Hạ nhẹ cằm và nhìn thẳng về màn hình.", "ngửa cổ"),
}


def posture_text(group, code=None, number=0, changed=False, variant=None):
    if group == "NECK_TRUNK":
        if code not in POSTURE_GUIDANCE:
            title = "Tư thế cổ và lưng" if number >= 2 else "Chưa xác định được kiểu sai"
            tip = "Hãy kiểm tra lại tư thế cổ và lưng."
        else:
            title, tip, current = POSTURE_GUIDANCE[code]
            if number >= 2 and changed:
                title = "Cổ và lưng"
                tip = f"Hiện tại: {current}. {tip}"
                if code == "SLOUCH":
                    tip = "Hiện tại: gù lưng. Thử ngồi thẳng lại."
            elif number >= 2 and code == "SLOUCH":
                tip = "Lưng bạn vẫn đang khom. Hãy tạm dừng một chút để chỉnh lại tư thế."
    elif group == "SHOULDER_TILT":
        title = "Nhô vai" if variant == "raised" else "Lệch vai"
        tip = "Thả lỏng và đưa hai vai về ngang nhau."
    else:
        title, tip = "Đang ngồi quá gần màn hình", "Lùi ghế ra xa màn hình."
    if number >= 2:
        title = f"{title} · Nhắc lần {number}"
    return title, tip


def active_issues(state):
    """(nhóm, mã hình minh họa, số lần nhắc, tiêu đề, lời hướng dẫn)."""
    reminders = state.get("postureReminders") or {}
    issues = []
    code = state.get("postureClass")
    if state.get("neck") in BAD_STATES or code in POSTURE_GUIDANCE:
        group = "NECK_TRUNK"
        reminder = reminders.get(group) or {}
        number = reminder.get("number", 0)
        current = reminder.get("postureClass", code)
        issues.append((group, code, number, *posture_text(group, current, number, reminder.get("changed", False))))
    if not state.get("frontSkipped"):
        for group, metric, code in (("SHOULDER_TILT", "tilt", "SHOULDER"), ("TOO_CLOSE", "distance", "TOO_CLOSE")):
            if state.get(metric) in BAD_STATES:
                number = (reminders.get(group) or {}).get("number", 0)
                issues.append((group, code, number, *posture_text(group, number=number, variant=state.get("shoulderVariant"))))
    return issues or [(None, None, 0, *posture_text("NECK_TRUNK"))]
