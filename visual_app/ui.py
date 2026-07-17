"""Pyglet 3D window for the Stage-4 production-line scene."""

from __future__ import annotations

import json
import math
import os
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pyglet
from pyglet.gl import (
    GL_BLEND,
    GL_DEPTH_TEST,
    GL_LINES,
    GL_ONE_MINUS_SRC_ALPHA,
    GL_SRC_ALPHA,
    GL_TRIANGLES,
    glBlendFunc,
    glDisable,
    glEnable,
)
from pyglet.graphics.shader import Shader, ShaderProgram
from pyglet.math import Mat4, Vec3
from pyglet.window import key, mouse

from shared.communication import CommunicationNode, NodeSettings
from shared.logging import configure_json_logging
from visual_app.service import VisualApplicationService, build_scene
from visual_app.simulation import AABB, BoxKind

if TYPE_CHECKING:
    from visual_app.simulation.config import Vector3
    from visual_app.simulation.scene import SceneSnapshot

Color = tuple[float, float, float, float]

_VERTEX_SHADER = """
#version 330 core
in vec3 position;
in vec4 color;
uniform mat4 projection;
uniform mat4 view;
out vec4 vertex_color;
void main() {
    gl_Position = projection * view * vec4(position, 1.0);
    vertex_color = color;
}
"""

_FRAGMENT_SHADER = """
#version 330 core
in vec4 vertex_color;
out vec4 final_color;
void main() {
    final_color = vertex_color;
}
"""


@dataclass(slots=True)
class OrbitCamera:
    target_m: Vector3
    distance_m: float
    azimuth_deg: float
    elevation_deg: float

    def eye(self) -> Vector3:
        azimuth = math.radians(self.azimuth_deg)
        elevation = math.radians(self.elevation_deg)
        horizontal = self.distance_m * math.cos(elevation)
        return (
            self.target_m[0] + horizontal * math.cos(azimuth),
            self.target_m[1] + horizontal * math.sin(azimuth),
            self.target_m[2] + self.distance_m * math.sin(elevation),
        )

    def orbit(self, dx: float, dy: float) -> None:
        self.azimuth_deg = (self.azimuth_deg - dx * 0.35) % 360.0
        self.elevation_deg = max(-10.0, min(82.0, self.elevation_deg + dy * 0.3))

    def zoom(self, scroll_y: float) -> None:
        self.distance_m = max(1.1, min(7.0, self.distance_m * (0.9**scroll_y)))


def _add_cuboid(
    vertices: list[float],
    colors: list[float],
    indices: list[int],
    center: Vector3,
    size: Vector3,
    color: Color,
) -> None:
    cx, cy, cz = center
    hx, hy, hz = (value / 2.0 for value in size)
    first = len(vertices) // 3
    corners = (
        (cx - hx, cy - hy, cz - hz),
        (cx + hx, cy - hy, cz - hz),
        (cx + hx, cy + hy, cz - hz),
        (cx - hx, cy + hy, cz - hz),
        (cx - hx, cy - hy, cz + hz),
        (cx + hx, cy - hy, cz + hz),
        (cx + hx, cy + hy, cz + hz),
        (cx - hx, cy + hy, cz + hz),
    )
    for corner in corners:
        vertices.extend(corner)
        colors.extend(color)
    face_indices = (
        0, 2, 1, 0, 3, 2,
        4, 5, 6, 4, 6, 7,
        0, 1, 5, 0, 5, 4,
        1, 2, 6, 1, 6, 5,
        2, 3, 7, 2, 7, 6,
        3, 0, 4, 3, 4, 7,
    )
    indices.extend(first + value for value in face_indices)


def _cross(left: Vector3, right: Vector3) -> Vector3:
    return (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )


def _normalize(value: Vector3) -> Vector3:
    length = math.sqrt(sum(item * item for item in value))
    if length <= 1e-9:
        return (1.0, 0.0, 0.0)
    return tuple(item / length for item in value)  # type: ignore[return-value]


def _add_segment(
    vertices: list[float],
    colors: list[float],
    indices: list[int],
    start: Vector3,
    end: Vector3,
    radius: float,
    color: Color,
) -> None:
    direction = _normalize(tuple(end[i] - start[i] for i in range(3)))  # type: ignore[arg-type]
    reference: Vector3 = (0.0, 0.0, 1.0)
    if abs(direction[2]) > 0.92:
        reference = (0.0, 1.0, 0.0)
    side = _normalize(_cross(direction, reference))
    vertical = _normalize(_cross(side, direction))
    first = len(vertices) // 3
    for endpoint in (start, end):
        for side_sign, vertical_sign in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            point = tuple(
                endpoint[i]
                + side[i] * radius * side_sign
                + vertical[i] * radius * vertical_sign
                for i in range(3)
            )
            vertices.extend(point)
            colors.extend(color)
    segment_indices = (
        0, 2, 1, 0, 3, 2,
        4, 5, 6, 4, 6, 7,
        0, 1, 5, 0, 5, 4,
        1, 2, 6, 1, 6, 5,
        2, 3, 7, 2, 7, 6,
        3, 0, 4, 3, 4, 7,
    )
    indices.extend(first + value for value in segment_indices)


def _add_aabb_lines(
    vertices: list[float],
    colors: list[float],
    indices: list[int],
    bounds: AABB,
    color: Color,
) -> None:
    lower, upper = bounds.minimum_m, bounds.maximum_m
    first = len(vertices) // 3
    corners = (
        (lower[0], lower[1], lower[2]),
        (upper[0], lower[1], lower[2]),
        (upper[0], upper[1], lower[2]),
        (lower[0], upper[1], lower[2]),
        (lower[0], lower[1], upper[2]),
        (upper[0], lower[1], upper[2]),
        (upper[0], upper[1], upper[2]),
        (lower[0], upper[1], upper[2]),
    )
    for corner in corners:
        vertices.extend(corner)
        colors.extend(color)
    for left, right in (
        (0, 1), (1, 2), (2, 3), (3, 0),
        (4, 5), (5, 6), (6, 7), (7, 4),
        (0, 4), (1, 5), (2, 6), (3, 7),
    ):
        indices.extend((first + left, first + right))


class ProductionLineWindow(pyglet.window.Window):
    """Non-blocking Stage-4 3D visualization and operator controls."""

    def __init__(self, auto_close_ms: int = 0) -> None:
        super().__init__(
            width=1280,
            height=760,
            caption="PLC高度分拣系统 - 3D生产线（阶段4）",
            resizable=True,
            vsync=True,
        )
        self.set_minimum_size(900, 600)
        self.scene = build_scene()
        self.logger = configure_json_logging("visual_app")
        self.node = CommunicationNode(
            NodeSettings.from_project_config("visual_app"),
            self.logger,
        )
        self.service = VisualApplicationService(self.node, self.scene)
        self.program = ShaderProgram(
            Shader(_VERTEX_SHADER, "vertex"),
            Shader(_FRAGMENT_SHADER, "fragment"),
        )
        camera = self.scene.config.camera
        self.camera = OrbitCamera(
            camera.target_m,
            camera.distance_m,
            camera.azimuth_deg,
            camera.elevation_deg,
        )
        self._closing = False
        self._draw_timestamps: list[float] = []
        self._operator_message = "H生成高箱 / L生成低箱 / 空格暂停 / R复位 / 鼠标拖动旋转 / 滚轮缩放"
        self._title_label = pyglet.text.Label(
            "PLC高度分拣 3D生产线",
            x=18,
            y=self.height - 18,
            anchor_y="top",
            font_size=16,
            color=(235, 244, 255, 255),
        )
        self._status_label = pyglet.text.Label(
            "",
            x=18,
            y=self.height - 52,
            anchor_y="top",
            multiline=True,
            width=510,
            font_size=10,
            color=(225, 232, 240, 255),
        )
        self._help_label = pyglet.text.Label(
            self._operator_message,
            x=18,
            y=16,
            font_size=10,
            color=(205, 220, 235, 255),
        )
        glEnable(GL_DEPTH_TEST)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        self.node.start()
        pyglet.clock.schedule_interval(self._update, 1.0 / 60.0)
        if auto_close_ms > 0:
            pyglet.clock.schedule_once(lambda _dt: self.close(), auto_close_ms / 1000.0)

    def _update(self, delta_time_s: float) -> None:
        if self._closing:
            return
        try:
            self.service.tick(min(delta_time_s, 0.1))
        except Exception as exc:  # the UI reports unexpected runtime errors instead of swallowing them
            self.logger.exception("visual application tick failed")
            self._operator_message = f"运行错误：{type(exc).__name__}: {exc}"

    def on_draw(self) -> None:
        self._draw_timestamps.append(time.perf_counter())
        self.clear()
        snapshot = self.scene.snapshot()
        mesh_vertices: list[float] = []
        mesh_colors: list[float] = []
        mesh_indices: list[int] = []
        self._build_mesh(snapshot, mesh_vertices, mesh_colors, mesh_indices)
        line_vertices: list[float] = []
        line_colors: list[float] = []
        line_indices: list[int] = []
        self._build_sensor_lines(snapshot, line_vertices, line_colors, line_indices)

        config = self.scene.config.camera
        projection = Mat4.perspective_projection(
            max(0.1, self.width / max(1, self.height)),
            config.near_m,
            config.far_m,
            55.0,
        )
        eye = self.camera.eye()
        view = Mat4.look_at(Vec3(*eye), Vec3(*self.camera.target_m), Vec3(0.0, 0.0, 1.0))
        self.program.use()
        self.program["projection"] = projection
        self.program["view"] = view
        mesh = self.program.vertex_list_indexed(
            len(mesh_vertices) // 3,
            GL_TRIANGLES,
            mesh_indices,
            position=("f", mesh_vertices),
            color=("f", mesh_colors),
        )
        mesh.draw(GL_TRIANGLES)
        mesh.delete()
        lines = self.program.vertex_list_indexed(
            len(line_vertices) // 3,
            GL_LINES,
            line_indices,
            position=("f", line_vertices),
            color=("f", line_colors),
        )
        lines.draw(GL_LINES)
        lines.delete()
        self.program.stop()

        glDisable(GL_DEPTH_TEST)
        self._refresh_hud(snapshot)
        self._title_label.draw()
        self._status_label.draw()
        self._help_label.text = self._operator_message
        self._help_label.draw()
        glEnable(GL_DEPTH_TEST)

    def _build_mesh(
        self,
        snapshot: SceneSnapshot,
        vertices: list[float],
        colors: list[float],
        indices: list[int],
    ) -> None:
        _add_cuboid(vertices, colors, indices, (0.35, 0.0, -0.025), (3.2, 2.2, 0.05), (0.10, 0.13, 0.16, 1.0))
        conveyor = self.scene.config.conveyor.platform
        _add_cuboid(vertices, colors, indices, conveyor.center_m, conveyor.size_m, (0.17, 0.31, 0.42, 1.0))
        _add_cuboid(vertices, colors, indices, (0.20, 0.0, 0.108), (1.76, 0.38, 0.016), (0.12, 0.53, 0.62, 1.0))
        for name, platform in self.scene.config.targets.items():
            color = (0.19, 0.55, 0.29, 1.0) if name == "left" else (0.20, 0.38, 0.73, 1.0)
            _add_cuboid(vertices, colors, indices, platform.center_m, platform.size_m, color)

        box = snapshot.box
        if box is not None:
            box_color = (0.95, 0.47, 0.14, 1.0) if box.kind is BoxKind.HIGH else (0.96, 0.72, 0.18, 1.0)
            if box.dropped:
                box_color = (0.70, 0.10, 0.10, 1.0)
            _add_cuboid(vertices, colors, indices, box.position_m, box.size_m, box_color)

        points = self.scene.geometry.link_points(snapshot.robot_joints)
        link_colors: tuple[Color, ...] = (
            (0.72, 0.75, 0.80, 1.0),
            (0.96, 0.54, 0.12, 1.0),
            (0.86, 0.89, 0.93, 1.0),
            (0.96, 0.54, 0.12, 1.0),
            (0.86, 0.89, 0.93, 1.0),
            (0.96, 0.54, 0.12, 1.0),
            (0.32, 0.36, 0.42, 1.0),
        )
        for index, (start, end) in enumerate(zip(points[:-1], points[1:], strict=True)):
            _add_segment(vertices, colors, indices, start, end, 0.045 if index < 3 else 0.032, link_colors[index])
        for point in points[:-1]:
            _add_cuboid(vertices, colors, indices, point, (0.09, 0.09, 0.09), (0.18, 0.20, 0.23, 1.0))

        tcp = snapshot.tcp_pose.position_m
        opening = 0.025 if snapshot.gripper_closed else 0.075
        for sign in (-1.0, 1.0):
            finger = (tcp[0], tcp[1] + sign * opening / 2.0, tcp[2] - 0.035)
            _add_cuboid(vertices, colors, indices, finger, (0.07, 0.018, 0.10), (0.18, 0.22, 0.27, 1.0))

    def _build_sensor_lines(
        self,
        snapshot: SceneSnapshot,
        vertices: list[float],
        colors: list[float],
        indices: list[int],
    ) -> None:
        for name, sensor in self.scene.config.sensors.items():
            active_name = name
            active = snapshot.sensors.get(active_name, False)
            color: Color = (0.20, 1.0, 0.35, 1.0) if active else (0.10, 0.76, 0.96, 0.75)
            _add_aabb_lines(vertices, colors, indices, sensor.volume, color)

    def _refresh_hud(self, snapshot: SceneSnapshot) -> None:
        network = self.node.snapshot()
        service = self.service.snapshot()
        peers = "  ".join(
            f"{name}:{'在线' if peer.heartbeat_age_ms is not None and peer.heartbeat_age_ms <= self.node.settings.heartbeat_timeout_s * 1000 else '等待'}"
            for name, peer in network.peers.items()
        )
        sensor_text = "  ".join(
            f"{name}:{'ON' if active else '--'}" for name, active in snapshot.sensors.items()
        )
        box_text = "无"
        if snapshot.box is not None:
            box = snapshot.box
            box_text = (
                f"{box.box_id}/{box.kind.value}  p=({box.position_m[0]:+.2f},"
                f"{box.position_m[1]:+.2f},{box.position_m[2]:+.2f})  "
                f"附着={box.attached} 掉落={box.dropped}"
            )
        fault = snapshot.fault_code or service.last_error or "无"
        self._status_label.text = (
            f"网络  {peers}  |  收:{network.received_count} 发:{network.sent_count} ACK:{network.command_ack_count}\n"
            f"trace_id: {snapshot.trace_id or '-'}\n"
            f"箱体: {box_text}\n"
            f"传感器: {sensor_text}\n"
            f"机器人: {snapshot.robot_state}  夹爪:{'闭合' if snapshot.gripper_closed else '打开'}  "
            f"决策:{service.expected_direction or '-'}  暂停:{snapshot.paused}\n"
            f"消息: {service.last_business_message}\n"
            f"故障: {fault}"
        )

    def on_key_press(self, symbol: int, modifiers: int) -> None:
        del modifiers
        try:
            if symbol == key.H:
                trace_id = self.service.spawn_box(BoxKind.HIGH)
                self._operator_message = f"已生成高箱，trace={trace_id}"
            elif symbol == key.L:
                trace_id = self.service.spawn_box(BoxKind.LOW)
                self._operator_message = f"已生成低箱，trace={trace_id}"
            elif symbol == key.SPACE:
                paused = not self.scene.snapshot().paused
                self.scene.set_paused(paused)
                self._operator_message = "场景已暂停" if paused else "场景已继续"
            elif symbol == key.R:
                self.service.reset()
                self._operator_message = "场景、传感器和本地故障已复位"
            elif symbol == key.C:
                point = self.scene.geometry.link_points(self.scene.snapshot().robot_joints)[3]
                margin = 0.055
                self.scene.add_collision_obstacle(
                    AABB(
                        "operator_collision_block",
                        tuple(value - margin for value in point),  # type: ignore[arg-type]
                        tuple(value + margin for value in point),  # type: ignore[arg-type]
                    )
                )
                self._operator_message = "已在机器人连杆处注入碰撞障碍（Busy/Paused 时触发）"
            elif symbol == key.F:
                self.camera = OrbitCamera((0.45, 0.0, 0.25), 2.8, 145.0, 28.0)
                self._operator_message = "摄像机已恢复默认视角"
        except (RuntimeError, ValueError) as exc:
            self._operator_message = f"操作被拒绝：{exc}"

    def on_mouse_drag(
        self,
        x: int,
        y: int,
        dx: int,
        dy: int,
        buttons: int,
        modifiers: int,
    ) -> None:
        del x, y, modifiers
        if buttons & mouse.LEFT:
            self.camera.orbit(dx, dy)

    def on_mouse_scroll(self, x: int, y: int, scroll_x: float, scroll_y: float) -> None:
        del x, y, scroll_x
        self.camera.zoom(scroll_y)

    def on_resize(self, width: int, height: int) -> None:
        super().on_resize(width, height)
        self._title_label.y = height - 18
        self._status_label.y = height - 52

    def close(self) -> None:
        if not self._closing:
            self._closing = True
            pyglet.clock.unschedule(self._update)
            self._write_fps_metrics()
            self.node.stop()
        super().close()

    def on_close(self) -> None:
        self.close()

    def _write_fps_metrics(self) -> None:
        output_value = os.environ.get("HEIGHT_SORT_FPS_METRICS_FILE", "")
        if not output_value:
            return
        timestamps = self._draw_timestamps
        intervals_ms = [
            (right - left) * 1000.0
            for left, right in zip(timestamps, timestamps[1:], strict=False)
            if right > left
        ]
        duration_s = timestamps[-1] - timestamps[0] if len(timestamps) >= 2 else 0.0
        ordered = sorted(intervals_ms)
        p95_index = round((len(ordered) - 1) * 0.95) if ordered else 0
        report = {
            "frames": len(timestamps),
            "duration_s": round(duration_s, 6),
            "average_fps": round((len(timestamps) - 1) / duration_s, 3)
            if duration_s > 0.0
            else 0.0,
            "mean_frame_ms": round(statistics.fmean(intervals_ms), 3)
            if intervals_ms
            else 0.0,
            "p95_frame_ms": round(ordered[p95_index], 3) if ordered else 0.0,
            "width": self.width,
            "height": self.height,
        }
        output = Path(output_value).expanduser()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


def run_visual_window(auto_close_ms: int | None = None) -> int:
    if auto_close_ms is None:
        auto_close_ms = int(os.environ.get("HEIGHT_SORT_UI_SMOKE_MS", "0"))
    ProductionLineWindow(auto_close_ms)
    pyglet.app.run()
    return 0
