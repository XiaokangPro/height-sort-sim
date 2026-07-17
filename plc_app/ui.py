"""Tk PLC workbench for the finite Stage-2 language and scan service."""

from __future__ import annotations

import os
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from plc_app.plc import (
    LadderProgram,
    PLCCompileError,
    PLCExecutor,
    compile_st,
    ir_to_ladder,
    ir_to_st,
    ladder_to_ir,
)
from plc_app.service import PLCApplicationService
from shared.communication import CommunicationNode, NodeSettings
from shared.config import PROJECT_ROOT, load_json_config
from shared.logging import configure_json_logging

EXAMPLE_PATH = PROJECT_ROOT / "plc_app" / "examples" / "height_sort.st"


class PLCWindow:
    def __init__(self) -> None:
        self.logger = configure_json_logging("plc_app")
        self.node = CommunicationNode(NodeSettings.from_project_config("plc_app"), self.logger)
        self.node.start()
        self.root = tk.Tk()
        self.root.title("PLC电气逻辑程序 - 阶段2")
        self.root.geometry("1180x760")
        self.root.minsize(920, 620)
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self._closing = False
        self._service: PLCApplicationService | None = None

        self.compile_status = tk.StringVar(value="尚未编译")
        self.scan_status = tk.StringVar(value="扫描：STOPPED")
        self.network_status = tk.StringVar(value="通信：启动中")
        self.cycle_status = tk.StringVar(value="等待信号")
        self.last_message = tk.StringVar(value="尚无消息")
        self.error_status = tk.StringVar(value="无")
        self._build_widgets()
        self.source_editor.insert("1.0", EXAMPLE_PATH.read_text(encoding="utf-8"))
        self._compile_and_load(run_after=True)
        self.root.after(50, self._poll)
        smoke_ms = int(os.environ.get("HEIGHT_SORT_UI_SMOKE_MS", "0"))
        if smoke_ms > 0:
            self.root.after(smoke_ms, self._close)

    def _build_widgets(self) -> None:
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)
        header = ttk.Frame(outer)
        header.pack(fill=tk.X)
        ttk.Label(header, text="PLC电气逻辑程序", font=("Microsoft YaHei UI", 16, "bold")).pack(
            side=tk.LEFT
        )
        ttk.Label(header, text="有限ST/SCL · 统一IR · 固定扫描周期", foreground="#555555").pack(
            side=tk.LEFT, padx=12
        )

        toolbar = ttk.Frame(outer)
        toolbar.pack(fill=tk.X, pady=(8, 8))
        for text, command in (
            ("编译并装载", self._compile_and_load),
            ("运行", self._run),
            ("暂停", self._pause),
            ("单步", self._step),
            ("复位", self._reset),
            ("ST → 梯形图", self._st_to_ladder),
            ("梯形图 → ST", self._ladder_to_st),
        ):
            ttk.Button(toolbar, text=text, command=command).pack(side=tk.LEFT, padx=(0, 6))

        body = ttk.Panedwindow(outer, orient=tk.HORIZONTAL)
        body.pack(fill=tk.BOTH, expand=True)
        editor_frame = ttk.Frame(body)
        monitor_frame = ttk.Frame(body, width=400)
        body.add(editor_frame, weight=3)
        body.add(monitor_frame, weight=2)

        notebook = ttk.Notebook(editor_frame)
        notebook.pack(fill=tk.BOTH, expand=True)
        st_tab = ttk.Frame(notebook)
        ladder_tab = ttk.Frame(notebook)
        notebook.add(st_tab, text="ST/SCL文本")
        notebook.add(ladder_tab, text="有限梯形图模型（JSON）")

        self.source_editor = tk.Text(
            st_tab,
            undo=True,
            wrap=tk.NONE,
            font=("Cascadia Mono", 10),
            tabs=(28,),
        )
        self.source_editor.pack(fill=tk.BOTH, expand=True)
        self.source_editor.tag_configure("compile_error", background="#ffcccc")
        self.ladder_editor = tk.Text(
            ladder_tab, undo=True, wrap=tk.NONE, font=("Cascadia Mono", 9)
        )
        self.ladder_editor.pack(fill=tk.BOTH, expand=True)

        status_box = ttk.LabelFrame(monitor_frame, text="运行与通信状态", padding=8)
        status_box.pack(fill=tk.X, padx=(8, 0))
        for value in (
            self.compile_status,
            self.scan_status,
            self.network_status,
            self.cycle_status,
            self.last_message,
        ):
            ttk.Label(status_box, textvariable=value, wraplength=365).pack(anchor=tk.W, pady=2)
        ttk.Label(status_box, text="最后错误：").pack(anchor=tk.W, pady=(6, 0))
        ttk.Label(
            status_box, textvariable=self.error_status, foreground="#a00000", wraplength=365
        ).pack(anchor=tk.W)

        variable_box = ttk.LabelFrame(monitor_frame, text="变量监视表", padding=8)
        variable_box.pack(fill=tk.BOTH, expand=True, padx=(8, 0), pady=(8, 0))
        self.variable_tree = ttk.Treeview(
            variable_box,
            columns=("name", "area", "type", "value"),
            show="headings",
            height=18,
        )
        self.variable_tree.heading("name", text="变量")
        self.variable_tree.heading("area", text="区域")
        self.variable_tree.heading("type", text="类型")
        self.variable_tree.heading("value", text="值")
        self.variable_tree.column("name", width=125, anchor=tk.W)
        self.variable_tree.column("area", width=80, anchor=tk.CENTER)
        self.variable_tree.column("type", width=65, anchor=tk.CENTER)
        self.variable_tree.column("value", width=180, anchor=tk.W)
        self.variable_tree.pack(fill=tk.BOTH, expand=True)

    def run(self) -> None:
        self.root.mainloop()

    def _new_service(self, source: str) -> PLCApplicationService:
        runtime = load_json_config("config/runtime.json")
        stamp = f"{time.time_ns()}"
        scan_log = PROJECT_ROOT / "logs" / "plc_scans" / f"plc-{stamp}.jsonl"
        executor = PLCExecutor(compile_st(source), scan_log)
        return PLCApplicationService(
            self.node,
            executor,
            scan_period_s=float(runtime["plc_scan_period_ms"]) / 1000.0,
            automatic_cycle_reset=True,
            fault_timeout_s=float(runtime["plc_fault_timeout_s"]),
        )

    def _compile_and_load(self, run_after: bool = False) -> None:
        self.source_editor.tag_remove("compile_error", "1.0", tk.END)
        source = self.source_editor.get("1.0", "end-1c")
        try:
            replacement = self._new_service(source)
        except PLCCompileError as exc:
            self._show_compile_error(exc)
            return
        except Exception as exc:
            self.compile_status.set(f"编译失败：{exc}")
            self.error_status.set(str(exc))
            self.logger.exception("PLC compile/load failed")
            return

        old = self._service
        if old is not None:
            old.close()
        self._service = replacement
        self._service.start(running=run_after or old is None)
        self.compile_status.set("编译成功：已装载统一PLC IR")
        self.error_status.set("无")

    def _show_compile_error(self, error: PLCCompileError) -> None:
        start = f"{error.line}.{max(0, error.column - 1)}"
        end = f"{error.line}.end"
        self.source_editor.tag_add("compile_error", start, end)
        self.source_editor.see(start)
        self.source_editor.mark_set(tk.INSERT, start)
        self.compile_status.set(f"编译失败：第{error.line}行，第{error.column}列")
        self.error_status.set(str(error))

    def _run(self) -> None:
        if self._service is not None:
            self._service.run()

    def _pause(self) -> None:
        if self._service is not None:
            self._service.pause()

    def _step(self) -> None:
        if self._service is None:
            return
        try:
            self._service.step()
        except RuntimeError as exc:
            self.error_status.set(str(exc))

    def _reset(self) -> None:
        if self._service is not None:
            self._service.reset_cycle()

    def _st_to_ladder(self) -> None:
        try:
            program = compile_st(self.source_editor.get("1.0", "end-1c"))
            text = ir_to_ladder(program).to_json()
        except PLCCompileError as exc:
            self._show_compile_error(exc)
            return
        except Exception as exc:
            self.error_status.set(str(exc))
            self.logger.exception("ST to ladder conversion failed")
            return
        self.ladder_editor.delete("1.0", tk.END)
        self.ladder_editor.insert("1.0", text)
        self.compile_status.set("ST已通过统一IR转换为有限梯形图")

    def _ladder_to_st(self) -> None:
        try:
            ladder = LadderProgram.from_json(self.ladder_editor.get("1.0", "end-1c"))
            source = ir_to_st(ladder_to_ir(ladder))
            compile_st(source)
        except Exception as exc:
            self.error_status.set(f"梯形图转换失败：{exc}")
            self.logger.exception("ladder to ST conversion failed")
            return
        self.source_editor.delete("1.0", tk.END)
        self.source_editor.insert("1.0", source)
        self.compile_status.set("有限梯形图已通过统一IR转换为ST")

    def _poll(self) -> None:
        if self._closing:
            return
        try:
            if self._service is not None:
                self._service.process_network()
                self._service.dispatch_outputs()
                self._refresh_plc_status()
            self._refresh_network_status()
        except Exception as exc:
            self.error_status.set(str(exc))
            self.logger.exception("PLC UI polling failed")
        self.root.after(50, self._poll)

    def _refresh_plc_status(self) -> None:
        assert self._service is not None
        service_snapshot = self._service.snapshot()
        executor_snapshot = self._service.executor.snapshot()
        self.scan_status.set(
            f"扫描：{service_snapshot.scan_state.value} | 次数 {executor_snapshot.scan_count} | "
            f"最近 {executor_snapshot.last_scan_duration_ms:.3f} ms"
        )
        self.cycle_status.set(service_snapshot.last_business_message)
        if service_snapshot.last_error:
            self.error_status.set(service_snapshot.last_error)
        children = self.variable_tree.get_children()
        if children:
            self.variable_tree.delete(*children)
        area_labels = {"INPUT": "输入", "OUTPUT": "输出", "INTERNAL": "内部"}
        for variable in executor_snapshot.variables.values():
            if variable.hidden:
                continue
            self.variable_tree.insert(
                "",
                tk.END,
                values=(
                    variable.name,
                    area_labels[variable.area.value],
                    variable.plc_type.value,
                    str(variable.value),
                ),
            )

    def _refresh_network_status(self) -> None:
        snapshot = self.node.snapshot()
        peers = "，".join(f"{name}={peer.state}" for name, peer in snapshot.peers.items())
        self.network_status.set(
            f"通信：{'运行' if snapshot.running else '停止'} | {peers} | "
            f"收{snapshot.received_count}/发{snapshot.sent_count}/ACK{snapshot.command_ack_count}"
        )
        self.last_message.set(snapshot.last_message)
        if snapshot.last_error != "无":
            self.error_status.set(snapshot.last_error)

    def _close(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            if self._service is not None:
                self._service.close()
            self.node.stop()
        finally:
            self.root.destroy()


def run_plc_window() -> int:
    PLCWindow().run()
    return 0
