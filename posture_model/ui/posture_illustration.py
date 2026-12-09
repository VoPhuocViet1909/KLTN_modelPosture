"""Minh họa tư thế ngồi từ loại cảnh báo bằng mô hình 3D chiếu lên Qt."""
from functools import lru_cache
from math import cos, radians, sin

import numpy as np
from PySide6.QtCore import QSignalBlocker, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPicture, QPolygonF
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ui.tokens import color


# Các mốc giải phẫu có chủ ý phóng đại để người dùng thấy cách chỉnh ở kích thước nhỏ.
# Tọa độ theo thứ tự ngang vai, chiều cao, hướng về màn hình.
POSES = {
    "GOOD": (1.23, 0.01, 1.58, 0.00, 1.91, 0.04, 0),
    "FORWARD_HEAD": (1.23, 0.01, 1.58, 0.00, 1.88, 0.33, -8),
    "SLOUCH": (1.20, -0.11, 1.48, 0.22, 1.78, 0.36, -12),
    "LEAN_FORWARD": (1.20, 0.18, 1.52, 0.38, 1.81, 0.51, -8),
    "LEAN_BACKWARD": (1.20, -0.16, 1.50, -0.39, 1.83, -0.47, 7),
    "NECK_EXTENSION": (1.23, 0.01, 1.58, 0.00, 1.92, -0.03, 34),
    "SHOULDER": (1.23, 0.01, 1.58, 0.00, 1.91, 0.04, 0),
    "TOO_CLOSE": (1.23, 0.01, 1.58, 0.00, 1.91, 0.04, 0),
}

HEAD_ISSUES = {"FORWARD_HEAD", "NECK_EXTENSION"}
BACK_ISSUES = {"SLOUCH", "LEAN_FORWARD", "LEAN_BACKWARD"}


@lru_cache(maxsize=1)
def sphere_faces():
    latitudes = np.linspace(-np.pi / 2, np.pi / 2, 15)[:, None]
    longitudes = np.linspace(0, 2 * np.pi, 25)[None, :]
    x = np.cos(latitudes) * np.cos(longitudes)
    z = np.cos(latitudes) * np.sin(longitudes)
    grid = np.stack((x, np.broadcast_to(np.sin(latitudes), x.shape), z), axis=-1)
    return np.stack((grid[:-1, :-1], grid[1:, :-1], grid[1:, 1:], grid[:-1, 1:]), axis=2).reshape(-1, 4, 3)


CUBE = np.array([
    [(-1, -1, -1), (-1, -1, 1), (-1, 1, 1), (-1, 1, -1)],
    [(1, -1, -1), (1, 1, -1), (1, 1, 1), (1, -1, 1)],
    [(-1, -1, -1), (1, -1, -1), (1, -1, 1), (-1, -1, 1)],
    [(-1, 1, -1), (-1, 1, 1), (1, 1, 1), (1, 1, -1)],
    [(-1, -1, -1), (-1, 1, -1), (1, 1, -1), (1, -1, -1)],
    [(-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)],
], dtype=float)


def seated_model(pose, show_desk):
    """Tạo các mặt 3D và vị trí cần nhấn mạnh của hình."""
    objects = []
    waist_y, waist_z, shoulder_y, shoulder_z, head_y, head_z, pitch = POSES[pose]
    person_offset = np.array((0, 0, 0.47 if pose == "TOO_CLOSE" else 0))
    shirt, pants = color("primary"), color("chart-5")
    frame, seat = color("muted-foreground"), color("input")
    warning, skin = color("destructive"), color("secondary")
    head_color = warning if pose in HEAD_ISSUES else skin
    shirt_color = warning if pose in BACK_ISSUES else shirt
    shoulder_color = warning if pose == "SHOULDER" else shirt_color

    def shape(mesh, center, size, tint, basis=None, offset=person_offset):
        vertices = mesh * size
        if basis is not None:
            vertices = vertices @ basis
        objects.append((vertices + center + offset, tint))

    def ball(center, size, tint, basis=None):
        shape(sphere_faces(), center, size, tint, basis)

    def box(center, size, tint, fixed=False):
        shape(CUBE, center, size, tint, offset=0 if fixed else person_offset)

    def limb(start, end, width, depth, tint, padding=0):
        start, end = np.asarray(start), np.asarray(end)
        direction = end - start
        length = np.linalg.norm(direction)
        axis = direction / length
        reference = (1, 0, 0) if abs(axis[0]) < 0.8 else (0, 0, 1)
        across = np.cross(axis, reference)
        across /= np.linalg.norm(across)
        basis = np.stack((np.cross(axis, across), axis, across))
        ball((start + end) / 2, (width, length / 2 + padding, depth), tint, basis)

    # Ghế đi cùng người trong ví dụ ngồi quá gần; bàn và màn hình giữ vị trí.
    box((0, .79, -.02), (.36, .045, .35), seat)
    box((0, 1.14, -.40), (.31, .29, .045), seat)
    box((0, .83, -.40), (.11, .16, .035), frame)
    box((0, .43, -.04), (.042, .33, .042), frame)
    box((0, .105, -.04), (.37, .026, .25), frame)
    if show_desk:
        box((0, .99, 1.15), (.68, .04, .33), seat, fixed=True)
        for side in (-1, 1):
            box((side * .61, .5, 1.35), (.035, .49, .04), frame, fixed=True)
        box((0, 1.06, 1.27), (.20, .021, .13), frame, fixed=True)
        box((0, 1.29, 1.29), (.045, .23, .04), frame, fixed=True)
        box((0, 1.60, 1.29), (.38, .25, .045), frame, fixed=True)
        box((0, 1.60, 1.24), (.35, .218, .008), color("chart-2"), fixed=True)

    hip = (0, .96, -.025)
    waist = (0, waist_y, waist_z)
    chest = (0, shoulder_y - .08, shoulder_z - .02)
    head = np.array((0, head_y, head_z))
    ball(hip, (.255, .16, .20), pants)
    limb((0, .92, -.025), waist, .20, .14, shirt_color, .12)
    limb((0, waist_y - .1, waist_z), chest, .26, .17, shirt_color, .15)
    limb((0, shoulder_y, shoulder_z), (0, head_y - .07, head_z), .082, .075,
         head_color if pose in HEAD_ISSUES else skin, .047)
    angle = radians(pitch)
    head_basis = np.array(((1, 0, 0), (0, cos(angle), -sin(angle)), (0, sin(angle), cos(angle))))
    ball(head, (.138, .176, .144), head_color, head_basis)
    nose = head + np.array((0, -.005, .149)) @ head_basis
    ball(nose, (.041, .038, .042), head_color, head_basis)
    ball(head + np.array((0, .094, -.043)) @ head_basis, (.142, .092, .126),
         warning if pose in HEAD_ISSUES else pants, head_basis)

    for side in (-1, 1):
        raised = .17 * side if pose == "SHOULDER" else 0
        shoulder = (side * .255, shoulder_y + raised, shoulder_z)
        elbow = (side * .32, 1.10 + raised * .55, .12 + shoulder_z * .42)
        wrist = (side * .23, 1.015, .52 + shoulder_z * .18)
        ball(shoulder, (.106, .12, .123), shoulder_color)
        limb((side * .12, shoulder_y - .04, shoulder_z), shoulder, .11, .12, shoulder_color, .057)
        limb(shoulder, elbow, .078, .080, shirt_color, .065)
        ball(elbow, (.066, .072, .067), skin)
        limb(elbow, wrist, .058, .061, skin, .057)
        ball(wrist, (.055, .046, .079), skin)
        ball(head + np.array((side * .092, .017, .106)) @ head_basis, (.018, .016, .016),
             color("foreground"), head_basis)

        thigh, knee = (side * .142, .92, .08), (side * .17, .83, .57)
        ankle = (side * .185, .14, .53)
        limb(thigh, knee, .126, .128, pants, .085)
        ball(knee, (.113, .113, .116), pants)
        limb(knee, ankle, .086, .090, pants, .066)
        ball((side * .185, .083, .62), (.105, .061, .168), frame)

    return objects, (nose + person_offset, np.array((0, nose[1], 1.23)))


def view_axes(front):
    yaw, elevation = radians(75 if front else 23), radians(9 if front else 13)
    across = np.array((sin(yaw), 0, cos(yaw)))
    horizontal_depth = np.array((-cos(yaw), 0, sin(yaw)))
    up = np.array((0, cos(elevation), 0)) - sin(elevation) * horizontal_depth
    depth = cos(elevation) * horizontal_depth + np.array((0, sin(elevation), 0))
    return np.stack((across, -up, depth))


@lru_cache(maxsize=12)
def scene(pose, front, show_distance):
    """Chiếu trực giao với tô sáng theo pháp tuyến và vẽ từ xa tới gần."""
    axes = view_axes(front)
    objects, distance_points = seated_model(pose, show_desk=not front)
    visible = []
    light = np.array((-0.6, .72, .35))
    for faces, tint in objects:
        normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
        towards_camera = normals @ axes[2] > 1e-8
        if not np.any(towards_camera):
            continue
        faces = faces[towards_camera]
        normals = normals[towards_camera]
        lighting = (normals @ light) / np.linalg.norm(normals, axis=1)
        shades = np.rint(np.clip(108 - 22 * lighting, 85, 141)).astype(int)
        hue = QColor(tint)
        palette = {shade: hue.darker(shade) if shade >= 100 else hue.lighter(200 - shade)
                   for shade in map(int, np.unique(shades))}
        projected_faces = faces @ axes.T
        depths = projected_faces[:, :, 2].mean(axis=1)
        visible.extend((depth, face, palette[shade])
                       for depth, face, shade in zip(depths, projected_faces[:, :, :2], shades))

    # Cùng khung nhìn và tỷ lệ cho cả hai tư thế khi đối chiếu.
    picture = QPicture()
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.Antialiasing)
    scale = 68
    center = QPointF(91 if front else 71, 151)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color("muted")))
    painter.drawEllipse(QRectF(16, 135, 154, 25))

    def point(xy):
        return center + QPointF(float(xy[0]) * scale, float(xy[1]) * scale)

    for _, face, paint in sorted(visible, key=lambda item: item[0]):
        painter.setBrush(paint)
        painter.setPen(QPen(paint, .65))
        painter.drawPolygon(QPolygonF([point(xy) for xy in face]))
    if show_distance:
        eye, screen = np.stack(distance_points) @ axes.T
        painter.setPen(QPen(QColor(color("destructive" if pose == "TOO_CLOSE" else "primary")), 2, Qt.DashLine))
        painter.drawLine(point(eye), point(screen))
    painter.end()
    return picture


class PoseFigure(QWidget):
    def __init__(self):
        super().__init__()
        self.pose = "GOOD"
        self.front = False
        self.show_distance = False
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self):
        return QSize(180, 164)

    def set_pose(self, pose, front=False, show_distance=False):
        if (self.pose, self.front, self.show_distance) != (pose, front, show_distance):
            self.pose, self.front, self.show_distance = pose, front, show_distance
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        scale = min(self.width() / 180, self.height() / 164)
        painter.translate((self.width() - 180 * scale) / 2, (self.height() - 164 * scale) / 2)
        painter.scale(scale, scale)
        painter.drawPicture(0, 0, scene(self.pose, self.front, self.show_distance))


class PostureIllustration(QWidget):
    def __init__(self):
        super().__init__()
        self._issues = ()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.choice = QComboBox()
        self.choice.setAccessibleName("Vấn đề cần xem minh họa")
        self.choice.setMinimumHeight(44)
        self.choice.currentIndexChanged.connect(self._show_pose)
        layout.addWidget(self.choice)
        row = QHBoxLayout()
        row.setSpacing(8)
        layout.addLayout(row)
        self.example_panel, self.example, self.example_label = self._add_figure(row, "Minh họa lỗi")
        _, self.reference, self.reference_label = self._add_figure(row, "Cách chỉnh")
        self.choice.hide()
        self._show_pose()

    @staticmethod
    def _add_figure(row, text):
        panel = QWidget()
        box = QVBoxLayout(panel)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        label = QLabel(text)
        label.setAlignment(Qt.AlignCenter)
        label.setObjectName("note")
        label.setWordWrap(True)
        label.setMinimumHeight(22)
        picture = PoseFigure()
        box.addWidget(picture)
        box.addWidget(label)
        row.addWidget(panel, 1)
        return panel, picture, label

    def set_issues(self, state, issues):
        items = tuple((code, title, tip) for code, title, tip in issues if code in POSES)
        self.setVisible(state == "GOOD" or (state == "BAD" and bool(items)))
        if items == self._issues:
            return
        selected = self.choice.currentData()
        self._issues = items
        with QSignalBlocker(self.choice):
            self.choice.clear()
            for code, title, _ in items:
                self.choice.addItem(title, code)
            if (index := self.choice.findData(selected)) >= 0:
                self.choice.setCurrentIndex(index)
        self.choice.setVisible(len(items) > 1)
        self._show_pose()

    def _show_pose(self):
        index = self.choice.currentIndex()
        self.example_panel.setVisible(index >= 0)
        self.reference_label.setText("Cách chỉnh" if index >= 0 else "Tư thế tham khảo")
        if index >= 0:
            code, title, tip = self._issues[index]
            front = code == "SHOULDER"
            show_distance = code == "TOO_CLOSE"
            self.example.set_pose(code, front, show_distance)
            self.example.setAccessibleName(f"Minh họa lỗi. {title}.")
            self.reference.set_pose("GOOD", front, show_distance)
            self.reference.setAccessibleName(f"Cách chỉnh. {tip}")
        else:
            self.reference.set_pose("GOOD")
            self.reference.setAccessibleName("Minh họa tư thế ngồi thẳng.")
