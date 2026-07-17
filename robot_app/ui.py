"""Tk status window and trajectory plot for the Stage-3 robot controller."""

from __future__ import annotations

import os
import time
import tkinter as tk
import uuid
from tkinter import ttk

from robot_app.robot import RobotController, RobotState
from robot_app.service import (
    RobotApplicationService,
    RobotCommandGate,
    build_robot_controller,
)
from shared.communication import CommunicationNode, NodeSettings
from shared.config import load_json_config
from shared.logging import configure_json_logging


class RobotWindow:
    COLORS = ("#d62728", "#1f77b4", "#2ca02c", "#9467bd", "#ff7f0e", "#17becf")

    def __init__(self) -> None:
        self.controller = build_robot_controller()
        self.logger = configure_json_logging("robot_app")
        gate = RobotCommandGate(self.controller)
        self.node = CommunicationNode(
            NodeSettings.from_project_config("robot_app"),
            self.logger,
            command_acceptor=gate.accept,
        )
        runtime = load_json_config("config/runtime.json")
        self.service = RobotApplicationService(
            self.node,
            self.controller,
            publish_hz=float(runtime["robot_state_publish_hz"]),
        )
        self.node.start()
        self.root = tk.Tk()
        self.root.title("六轴机器人仿真程序 - 阶段3")
        self.root.geometry("1120x760")
        self.root.minsize(920, 620)
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self._closing = False
        self._previous_tick = time.monotonic()

        self.state_text = tk.StringVar(value="Ready")
        self.program_text = tk.StringVar(value="程序：—")
        self.step_text = tk.StringVar(value="步骤：—")
        self.tcp_text = tk.StringVar(value="TCP：—")
        self.network_text = tk.StringVar(value="通信：启动中")
        self.business_text = tk.StringVar(value="等待启动命令")
        self.error_text = tk.StringVar(value="无")
        self._build_widgets()
        self.root.after(10, self._tick)
        smoke_ms = int(os.environ.get("HEIGHT_SORT_UI_SMOKE_MS", "0"))
        if smoke_ms > 0:
            self.root.after(smoke_ms, self._close)

    def _build_widgets(self) -> None:
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)
        header = ttk.Frame(outer)
        header.pack(fill=tk.X)
        ttk.Label(header, text="通用六轴机器人仿真", font=("Microsoft YaHei UI", 16, "bold")).pack(
            side=tk.LEFT
        )
        ttk.Label(
            header,
            text="参数化连杆 · FK/IK · Ruckig轨迹 · 离散碰撞",
            foreground="#555555",
        ).pack(side=tk.LEFT, padx=12)

        toolbar = ttk.Frame(outer)
        toolbar.pack(fill=tk.X, pady=(8, 8))
        for label, command in (
            ("程序1：向右", lambda: self._start_local(1)),
            ("程序2：向左", lambda: self._start_local(2)),
            ("暂停", self._pause),
            ("继续", self._resume),
            ("停止", self._stop),
            ("急停", self._estop),
            ("复位", self._reset),
        ):
            ttk.Button(toolbar, text=label, command=command).pack(side=tk.LEFT, padx=(0, 6))

        top = ttk.Panedwindow(outer, orient=tk.HORIZONTAL)
        top.pack(fill=tk.BOTH, expand=True)
        left = ttk.Frame(top)
        right = ttk.Frame(top, width=390)
        top.add(left, weight=3)
        top.add(right, weight=2)

        plot_box = ttk.LabelFrame(left, text="关节轨迹曲线（最近状态历史）", padding=8)
        plot_box.pack(fill=tk.BOTH, expand=True)
        self.canvas = tk.Canvas(plot_box, background="white", highlightthickness=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)
        legend = ttk.Frame(plot_box)
        legend.pack(fill=tk.X, pady=(5, 0))
        for index, color in enumerate(self.COLORS):
            ttk.Label(legend, text=f"J{index + 1}", foreground=color).pack(side=tk.LEFT, padx=8)

        status_box = ttk.LabelFrame(right, text="执行状态", padding=8)
        status_box.pack(fill=tk.X, padx=(8, 0))
        for value in (
            self.state_text,
            self.program_text,
            self.step_text,
            self.tcp_text,
            self.network_text,
            self.business_text,
        ):
            ttk.Label(status_box, textvariable=value, wraplength=350).pack(anchor=tk.W, pady=2)
        ttk.Label(status_box, text="最后错误：").pack(anchor=tk.W, pady=(6, 0))
        ttk.Label(
            status_box, textvariable=self.error_text, foreground="#a00000", wraplength=350
        ).pack(anchor=tk.W)

        joint_box = ttk.LabelFrame(right, text="六轴状态表", padding=8)
        joint_box.pack(fill=tk.BOTH, expand=True, padx=(8, 0), pady=(8, 0))
        self.joint_tree = ttk.Treeview(
            joint_box,
            columns=("joint", "position", "velocity", "limits"),
            show="headings",
            height=8,
        )
        for column, title, width in (
            ("joint", "轴", 42),
            ("position", "角度 rad", 78),
            ("velocity", "速度 rad/s", 85),
            ("limits", "限位 rad", 125),
        ):
            self.joint_tree.heading(column, text=title)
            self.joint_tree.column(column, width=width, anchor=tk.CENTER)
        self.joint_tree.pack(fill=tk.BOTH, expand=True)

    def run(self) -> None:
        self.root.mainloop()

    def _start_local(self, program_number: int) -> None:
        result = self.controller.start(program_number, str(uuid.uuid4()))
        self.business_text.set(result.reason)
        if not result.accepted:
            self.error_text.set(result.reason)

    def _pause(self) -> None:
        self._show_command(self.controller.pause())

    def _resume(self) -> None:
        self._show_command(self.controller.resume())

    def _stop(self) -> None:
        self._show_command(self.controller.stop())

    def _estop(self) -> None:
        self._show_command(self.controller.emergency_stop())

    def _reset(self) -> None:
        self._show_command(self.controller.reset())

    def _show_command(self, result: object) -> None:
        accepted = bool(getattr(result, "accepted"))
        reason = str(getattr(result, "reason"))
        self.business_text.set(reason)
        if accepted:
            self.error_text.set("无")
        else:
            self.error_text.set(reason)

    def _tick(self) -> None:
        if self._closing:
            return
        now = time.monotonic()
        delta = min(0.05, max(0.001, now - self._previous_tick))
        self._previous_tick = now
        try:
            self.service.tick(delta)
            self._refresh_status()
            self._draw_history()
        except Exception as exc:
            self.error_text.set(str(exc))
            self.logger.exception("robot UI update failed")
        self.root.after(10, self._tick)

    def _refresh_status(self) -> None:
        snapshot = self.controller.snapshot()
        state_color = {
            RobotState.READY: "就绪",
            RobotState.BUSY: "运行中",
            RobotState.DONE: "完成",
            RobotState.FAULT: "故障",
            RobotState.PAUSED: "暂停",
            RobotState.NOT_READY: "未就绪",
        }[snapshot.state]
        self.state_text.set(
            f"状态：{snapshot.state.value}（{state_color}） | 完成周期 {snapshot.completed_cycles}"
        )
        self.program_text.set(
            f"程序：{snapshot.program_number if snapshot.program_number is not None else '—'} | "
            f"夹爪：{snapshot.gripper_state} {snapshot.gripper_width_m:.3f} m"
        )
        self.step_text.set(
            f"步骤：{snapshot.active_step or '—'} | 进度 {snapshot.progress * 100:.1f}%"
        )
        position = snapshot.tcp_pose.position_m
        self.tcp_text.set(
            f"TCP：x={position[0]:.3f}, y={position[1]:.3f}, z={position[2]:.3f} m"
        )
        network = self.node.snapshot()
        peers = "，".join(f"{name}={peer.state}" for name, peer in network.peers.items())
        self.network_text.set(
            f"通信：{'运行' if network.running else '停止'} | {peers} | "
            f"收{network.received_count}/发{network.sent_count}/ACK{network.command_ack_count}"
        )
        service_snapshot = self.service.snapshot()
        self.business_text.set(service_snapshot.last_business_message)
        if snapshot.fault_code:
            self.error_text.set(f"{snapshot.fault_code}: {snapshot.fault_message}")
        children = self.joint_tree.get_children()
        if children:
            self.joint_tree.delete(*children)
        for index, spec in enumerate(self.controller.config.joints):
            self.joint_tree.insert(
                "",
                tk.END,
                values=(
                    spec.name,
                    f"{snapshot.joints[index]:+.4f}",
                    f"{snapshot.velocity_rad_s[index]:+.4f}",
                    f"[{spec.lower_rad:.2f}, {spec.upper_rad:.2f}]",
                ),
            )

    def _draw_history(self) -> None:
        self.canvas.delete("all")
        width = max(10, self.canvas.winfo_width())
        height = max(10, self.canvas.winfo_height())
        margin = 24
        self.canvas.create_line(margin, height / 2, width - margin, height / 2, fill="#cccccc")
        history = self.controller.history()[-300:]
        if len(history) < 2:
            self.canvas.create_text(
                width / 2,
                height / 2,
                text="启动程序后显示六轴轨迹",
                fill="#777777",
            )
            return
        start_time = history[0].elapsed_s
        duration = max(1e-6, history[-1].elapsed_s - start_time)
        max_abs = max(
            max(abs(spec.lower_rad), abs(spec.upper_rad))
            for spec in self.controller.config.joints
        )
        for joint_index, color in enumerate(self.COLORS):
            coordinates: list[float] = []
            for point in history:
                x = margin + (point.elapsed_s - start_time) / duration * (width - 2 * margin)
                y = height / 2 - point.joints[joint_index] / max_abs * (height / 2 - margin)
                coordinates.extend((x, y))
            self.canvas.create_line(*coordinates, fill=color, width=1.5)

    def _close(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            self.node.stop()
        finally:
            self.root.destroy()


def run_robot_window() -> int:
    RobotWindow().run()
    return 0
