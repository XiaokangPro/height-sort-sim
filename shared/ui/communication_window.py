"""Communication windows with explicit Stage-2 robot/visual signal simulation."""

from __future__ import annotations

import math
import os
import time
import tkinter as tk
from tkinter import ttk

from shared.communication import CommunicationNode, NetworkEvent, NodeSettings
from shared.logging import configure_json_logging

APP_TITLES = {
    "plc_app": "PLC通信监视器",
    "robot_app": "六轴机器人通信监视器",
    "visual_app": "3D程序通信监视器",
}


class CommunicationWindow:
    def __init__(self, app_name: str) -> None:
        self.app_name = app_name
        self.logger = configure_json_logging(app_name)
        self.node = CommunicationNode(NodeSettings.from_project_config(app_name), self.logger)
        self.node.start()
        self.root = tk.Tk()
        self.root.title(f"{APP_TITLES[app_name]} - 阶段2通信模拟")
        self.root.geometry("780x560")
        self.root.minsize(680, 480)
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self._closing = False
        self._joint_phase_started = time.monotonic()
        self._sensor_counter = 0
        self._last_box_id: str | None = None
        self._last_trace_id: str | None = None

        self.local_status = tk.StringVar(value="网络线程：启动中")
        self.last_message = tk.StringVar(value="尚无消息")
        self.counts = tk.StringVar(value="发送 0 | 接收 0 | ACK 0")
        self.errors = tk.StringVar(value="无")
        self.business = tk.StringVar(value="等待阶段2模拟消息")
        self.record_path = tk.StringVar(value=str(self.node.record_path))
        self.peer_vars = {
            peer: tk.StringVar(value=f"{peer}: 等待连接")
            for peer in ("plc_app", "robot_app", "visual_app")
            if peer != app_name
        }
        self._build_widgets()
        self.root.after(100, self._poll)
        if app_name == "robot_app":
            self.root.after(100, self._publish_joint_state)
        smoke_ms = int(os.environ.get("HEIGHT_SORT_UI_SMOKE_MS", "0"))
        if smoke_ms > 0:
            self.root.after(smoke_ms, self._close)

    def _build_widgets(self) -> None:
        outer = ttk.Frame(self.root, padding=16)
        outer.pack(fill=tk.BOTH, expand=True)
        ttk.Label(outer, text=APP_TITLES[self.app_name], font=("Microsoft YaHei UI", 17, "bold")).pack(anchor=tk.W)
        ttk.Label(
            outer,
            text="阶段2：共享通信与PLC联调信号模拟（尚非机器人/3D业务）",
            foreground="#555555",
        ).pack(anchor=tk.W, pady=(2, 12))

        status_frame = ttk.LabelFrame(outer, text="连接状态", padding=10)
        status_frame.pack(fill=tk.X)
        ttk.Label(status_frame, textvariable=self.local_status).pack(anchor=tk.W)
        for value in self.peer_vars.values():
            ttk.Label(status_frame, textvariable=value).pack(anchor=tk.W, pady=(3, 0))

        message_frame = ttk.LabelFrame(outer, text="消息状态", padding=10)
        message_frame.pack(fill=tk.X, pady=(12, 0))
        ttk.Label(message_frame, textvariable=self.last_message, wraplength=720).pack(anchor=tk.W)
        ttk.Label(message_frame, textvariable=self.counts).pack(anchor=tk.W, pady=(5, 0))
        ttk.Label(message_frame, text="最后错误：").pack(anchor=tk.W, pady=(5, 0))
        ttk.Label(message_frame, textvariable=self.errors, foreground="#a00000", wraplength=720).pack(anchor=tk.W)

        demo_frame = ttk.LabelFrame(outer, text="联调模拟", padding=10)
        demo_frame.pack(fill=tk.X, pady=(12, 0))
        ttk.Label(demo_frame, textvariable=self.business, wraplength=720).pack(anchor=tk.W)
        if self.app_name == "plc_app":
            ttk.Button(
                demo_frame,
                text="发送整数 1 到机器人",
                command=self._send_program_one,
            ).pack(anchor=tk.W, pady=(8, 0))
        elif self.app_name == "visual_app":
            ttk.Button(
                demo_frame,
                text="发送模拟高箱：高度 + 装载到位",
                command=lambda: self._send_sensor(True),
            ).pack(side=tk.LEFT, pady=(8, 0))
            ttk.Button(
                demo_frame,
                text="发送模拟低箱：高度 + 装载到位",
                command=lambda: self._send_sensor(False),
            ).pack(side=tk.LEFT, padx=(8, 0), pady=(8, 0))
        else:
            ttk.Label(demo_frame, text="每100 ms发布一次模拟六轴关节状态。", foreground="#555555").pack(anchor=tk.W, pady=(8, 0))

        record_frame = ttk.LabelFrame(outer, text="消息记录", padding=10)
        record_frame.pack(fill=tk.X, pady=(12, 0))
        ttk.Label(record_frame, textvariable=self.record_path, wraplength=720).pack(anchor=tk.W)

    def run(self) -> None:
        self.root.mainloop()

    def _send_program_one(self) -> None:
        envelope = self.node.send_command("robot_app", "robot.start", {"program_number": 1})
        self.business.set(f"已排队发送程序号 1，message_id={envelope.message_id}")

    def _send_sensor(self, is_high: bool = True) -> None:
        self._sensor_counter += 1
        box_id = f"phase2-box-{self._sensor_counter:04d}"
        envelope = self.node.send_command(
            "plc_app",
            "sensor.height_detected",
            {
                "sensor_id": "height-sensor-demo",
                "box_id": box_id,
                "height_m": 0.30 if is_high else 0.12,
                "is_high": is_high,
            },
        )
        self.node.send_command(
            "plc_app",
            "sensor.loading_complete",
            {"box_id": box_id, "complete": True},
            trace_id=envelope.trace_id,
        )
        self._last_box_id = box_id
        self._last_trace_id = envelope.trace_id
        height_class = "高箱" if is_high else "低箱"
        self.business.set(f"已发送模拟{height_class} {box_id} 的高度与装载信号")

    def _automatic_sensor(self) -> None:
        if self._closing:
            return
        peer = self.node.snapshot().peers.get("plc_app")
        if peer is not None and peer.state == "在线":
            self._send_sensor(True)
        self.root.after(5000, self._automatic_sensor)

    def _publish_joint_state(self) -> None:
        if self._closing:
            return
        elapsed = time.monotonic() - self._joint_phase_started
        positions = [round(0.35 * math.sin(elapsed + index * 0.4), 6) for index in range(6)]
        velocities = [round(0.35 * math.cos(elapsed + index * 0.4), 6) for index in range(6)]
        self.node.publish_state(
            "robot.joint_state",
            {"position_rad": positions, "velocity_rad_s": velocities},
            trace_id=self.node.factory.process_session_id,
        )
        self.business.set("正在发布模拟关节值：" + ", ".join(f"{value:+.3f}" for value in positions))
        self.root.after(100, self._publish_joint_state)

    def _poll(self) -> None:
        if self._closing:
            return
        for event in self.node.drain_events(200):
            self._handle_event(event)
        snapshot = self.node.snapshot()
        self.local_status.set("网络线程：运行中" if snapshot.running else "网络线程：已停止")
        for peer, value in self.peer_vars.items():
            peer_status = snapshot.peers[peer]
            age = "—" if peer_status.heartbeat_age_ms is None else f"{peer_status.heartbeat_age_ms} ms"
            value.set(f"{peer}: {peer_status.state}（心跳年龄 {age}）")
        self.last_message.set(snapshot.last_message)
        self.counts.set(
            f"发送 {snapshot.sent_count} | 接收 {snapshot.received_count} | "
            f"ACK {snapshot.command_ack_count} | 重复 {snapshot.duplicate_count} | "
            f"无效 {snapshot.invalid_count} | 超时 {snapshot.timeout_count}"
        )
        self.errors.set(snapshot.last_error)
        self.root.after(100, self._poll)

    def _handle_event(self, event: NetworkEvent) -> None:
        envelope = event.envelope
        if self.app_name == "robot_app" and envelope.type == "robot.start":
            program_number = int(envelope.payload["program_number"])
            self.business.set(
                f"机器人收到程序号 {program_number}；已ACK并开始阶段2状态模拟"
            )
            self.node.publish_state(
                "robot.execution_state",
                {
                    "state": "Busy",
                    "program_number": program_number,
                    "done": False,
                    "fault_code": None,
                },
                trace_id=envelope.trace_id,
            )
            self.root.after(
                1200,
                lambda trace_id=envelope.trace_id, program=program_number: self._finish_robot_demo(
                    trace_id, program
                ),
            )
        elif self.app_name == "visual_app" and envelope.type == "robot.joint_state":
            values = envelope.payload["position_rad"]
            self.business.set("3D程序收到模拟关节：" + ", ".join(f"{float(v):+.3f}" for v in values))
        elif self.app_name == "plc_app" and envelope.type == "sensor.height_detected":
            self.business.set(
                f"PLC收到传感器：box={envelope.payload['box_id']}，"
                f"height={float(envelope.payload['height_m']):.3f} m"
            )
        elif envelope.type in ("robot.command_ack", "system.command_ack"):
            self.business.set(
                f"收到ACK：accepted={envelope.payload['accepted']}，"
                f"duplicate={envelope.payload['duplicate']}，reason={envelope.payload['reason']}"
            )
        elif self.app_name == "visual_app" and envelope.type == "plc.sort_decision":
            direction = str(envelope.payload["direction"])
            self.business.set(f"收到PLC分拣决策：{direction}；将模拟目标到位信号")
            self.root.after(
                1600,
                lambda trace_id=envelope.trace_id, target=direction: self._send_target_demo(
                    trace_id, target
                ),
            )
        elif self.app_name == "visual_app" and envelope.type == "cycle.complete":
            self.business.set(
                f"PLC确认周期完成：{envelope.payload['box_id']} -> {envelope.payload['direction']}"
            )

    def _finish_robot_demo(self, trace_id: str, program_number: int) -> None:
        if self._closing:
            return
        self.node.publish_state(
            "robot.execution_state",
            {
                "state": "Done",
                "program_number": program_number,
                "done": True,
                "fault_code": None,
            },
            trace_id=trace_id,
        )
        self.business.set(f"阶段2机器人状态模拟完成：程序号 {program_number}")

    def _send_target_demo(self, trace_id: str, target: str) -> None:
        if self._closing or trace_id != self._last_trace_id or self._last_box_id is None:
            return
        self.node.send_command(
            "plc_app",
            "sensor.target_reached",
            {"box_id": self._last_box_id, "target": target, "reached": True},
            trace_id=trace_id,
        )
        self.business.set(f"已发送模拟目标到位：{self._last_box_id} -> {target}")

    def _close(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            self.node.stop()
        finally:
            self.root.destroy()


def run_communication_window(app_name: str) -> int:
    window = CommunicationWindow(app_name)
    window.run()
    return 0
