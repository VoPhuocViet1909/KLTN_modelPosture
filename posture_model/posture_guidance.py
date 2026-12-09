"""Vietnamese copy for local posture observations and reminders."""
POSTURE_GUIDANCE = {
    "FORWARD_HEAD": ("Đầu đang đưa ra trước", "Thu nhẹ cằm, đưa đầu về trên vai."),
    "SLOUCH": ("Gù lưng", "Thử ngồi thẳng lại và tựa nhẹ lưng vào ghế."),
    "LEAN_FORWARD": ("Đang cúi người về trước", "Đưa thân người về thẳng trên hông."),
    "LEAN_BACKWARD": ("Đang ngả người ra sau", "Đưa thân người nhẹ về phía trước, về thẳng trên hông."),
    "NECK_EXTENSION": ("Đang ngửa cổ", "Hạ nhẹ cằm và nhìn thẳng về màn hình."),
}


def neck_reminder(current, consistent, number):
    label, tip = POSTURE_GUIDANCE.get(current, ("Tư thế cổ và lưng", "Hãy kiểm tra lại tư thế cổ và lưng."))
    if number > 1 and current != consistent and current in POSTURE_GUIDANCE:
        if current == "SLOUCH":
            return "Cổ và lưng", "Hiện tại: gù lưng. Thử ngồi thẳng lại."
        return "Cổ và lưng", f"Hiện tại: {label.lower()}. {tip}"
    if number > 1 and current == "SLOUCH":
        tip = "Lưng bạn vẫn đang khom. Hãy tạm dừng một chút để chỉnh lại tư thế."
    return label, tip
