"""Vietnamese copy for local posture observations and reminders."""
POSTURE_GUIDANCE = {
    "FORWARD_HEAD": ("Đầu đang đưa ra trước", "Thu nhẹ cằm, đưa đầu về trên vai."),
    "SLOUCH": ("Đang gù lưng", "Duỗi nhẹ lưng và để vai thả lỏng."),
    "LEAN_FORWARD": ("Đang cúi người về trước", "Đưa thân người về thẳng trên hông."),
    "LEAN_BACKWARD": ("Đang ngả người ra sau", "Đưa thân người nhẹ về phía trước, về thẳng trên hông."),
    "NECK_EXTENSION": ("Đang ngửa cổ", "Hạ nhẹ cằm và nhìn thẳng về màn hình."),
}


def neck_reminder(current, consistent, number):
    label, tip = POSTURE_GUIDANCE.get(current, ("Tư thế cổ và lưng", "Kiểm tra lại tư thế cổ và lưng."))
    if number > 1 and current != consistent:
        return "Tư thế cổ và lưng", f"Hiện tại: {label.lower()}. {tip}" if current in POSTURE_GUIDANCE else tip
    if number > 1 and current == "SLOUCH":
        tip = "Lưng bạn vẫn đang khom. Hãy tạm dừng một chút để chỉnh lại tư thế."
    return label, tip
