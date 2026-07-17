"""Run Stage-5 acceptance scenarios with the three real application processes."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import socket
import statistics
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from shared.config import PROJECT_ROOT


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    box_mode: str
    cycles: int
    expected_status: str
    expected_fault: str | None = None
    robot_fault: str = "none"
    visual_fault: str = "none"
    sensor_delay_ms: float = 0.0
    timeout_s: float = 35.0
    restart_robot: bool = False


SCENARIOS: dict[str, Scenario] = {
    "high_right": Scenario("high_right", "high", 1, "passed"),
    "low_left": Scenario("low_left", "low", 1, "passed"),
    "robot_not_ready": Scenario(
        "robot_not_ready", "high", 1, "fault", "ROBOT_NOT_READY", "not_ready"
    ),
    "ik_failure": Scenario(
        "ik_failure", "high", 1, "fault", "IK_FAILED", "ik_failure"
    ),
    "robot_collision": Scenario(
        "robot_collision", "high", 1, "fault", "COLLISION", "collision"
    ),
    "box_drop": Scenario(
        "box_drop", "high", 1, "fault", "BOX_DROPPED", visual_fault="box_drop"
    ),
    "target_missing": Scenario(
        "target_missing", "low", 1, "fault", "TARGET_TIMEOUT", visual_fault="target_missing"
    ),
    "zmq_delay": Scenario(
        "zmq_delay", "high", 1, "passed", sensor_delay_ms=300.0
    ),
    "robot_restart": Scenario(
        "robot_restart",
        "high",
        1,
        "passed",
        expected_fault="COMM_TIMEOUT",
        timeout_s=55.0,
        restart_robot=True,
    ),
    "alternating_20": Scenario(
        "alternating_20", "alternating", 20, "passed", timeout_s=90.0
    ),
}


class _FileTime(ctypes.Structure):
    _fields_ = (("low", ctypes.c_uint32), ("high", ctypes.c_uint32))


class _ProcessMemoryCounters(ctypes.Structure):
    _fields_ = (
        ("cb", ctypes.c_uint32),
        ("page_fault_count", ctypes.c_uint32),
        ("peak_working_set_size", ctypes.c_size_t),
        ("working_set_size", ctypes.c_size_t),
        ("quota_peak_paged_pool_usage", ctypes.c_size_t),
        ("quota_paged_pool_usage", ctypes.c_size_t),
        ("quota_peak_non_paged_pool_usage", ctypes.c_size_t),
        ("quota_non_paged_pool_usage", ctypes.c_size_t),
        ("pagefile_usage", ctypes.c_size_t),
        ("peak_pagefile_usage", ctypes.c_size_t),
    )


class _ProcessEntry(ctypes.Structure):
    _fields_ = (
        ("size", ctypes.c_uint32),
        ("usage_count", ctypes.c_uint32),
        ("process_id", ctypes.c_uint32),
        ("default_heap_id", ctypes.c_size_t),
        ("module_id", ctypes.c_uint32),
        ("thread_count", ctypes.c_uint32),
        ("parent_process_id", ctypes.c_uint32),
        ("base_priority", ctypes.c_long),
        ("flags", ctypes.c_uint32),
        ("executable", ctypes.c_wchar * 260),
    )


def _filetime_seconds(value: _FileTime) -> float:
    return ((value.high << 32) | value.low) / 10_000_000.0


def _read_process_metrics(process_id: int) -> tuple[float, int] | None:
    if os.name != "nt":
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel32.GetProcessTimes.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(_FileTime),
        ctypes.POINTER(_FileTime),
        ctypes.POINTER(_FileTime),
        ctypes.POINTER(_FileTime),
    )
    psapi.GetProcessMemoryInfo.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(_ProcessMemoryCounters),
        ctypes.c_uint32,
    )
    handle = kernel32.OpenProcess(0x1000 | 0x0010, False, process_id)
    if not handle:
        return None
    try:
        creation = _FileTime()
        exit_time = _FileTime()
        kernel = _FileTime()
        user = _FileTime()
        if not kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            return None
        memory = _ProcessMemoryCounters()
        memory.cb = ctypes.sizeof(memory)
        if not psapi.GetProcessMemoryInfo(
            handle, ctypes.byref(memory), ctypes.sizeof(memory)
        ):
            return None
        return _filetime_seconds(kernel) + _filetime_seconds(user), int(
            memory.working_set_size
        )
    finally:
        kernel32.CloseHandle(handle)


def _process_parent_map() -> dict[int, int]:
    """Return a Windows process-id to parent-process-id snapshot."""
    if os.name != "nt":
        return {}
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.CreateToolhelp32Snapshot.argtypes = (ctypes.c_uint32, ctypes.c_uint32)
    kernel32.Process32FirstW.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(_ProcessEntry),
    )
    kernel32.Process32NextW.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(_ProcessEntry),
    )
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        return {}
    parents: dict[int, int] = {}
    try:
        entry = _ProcessEntry()
        entry.size = ctypes.sizeof(entry)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return {}
        while True:
            parents[int(entry.process_id)] = int(entry.parent_process_id)
            entry.size = ctypes.sizeof(entry)
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
        return parents
    finally:
        kernel32.CloseHandle(snapshot)


def _label_process_trees(roots: dict[int, str]) -> dict[int, str]:
    """Include venv launcher descendants in each measured application role."""
    labels = dict(roots)
    parents = _process_parent_map()
    changed = True
    while changed:
        changed = False
        for process_id, parent_process_id in parents.items():
            if process_id not in labels and parent_process_id in labels:
                labels[process_id] = labels[parent_process_id]
                changed = True
    return labels


class ResourceSampler:
    def __init__(self, interval_s: float = 0.5) -> None:
        self.interval_s = interval_s
        self.labels: dict[int, str] = {}
        self.samples: list[dict[str, Any]] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def add(self, label: str, process: subprocess.Popen[bytes]) -> None:
        self.labels[process.pid] = label

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="stage6-resource-sampler")
        self._thread.start()

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        return self.report()

    def _run(self) -> None:
        while not self._stop.is_set():
            timestamp = time.monotonic()
            values: dict[str, Any] = {}
            for process_id, label in _label_process_trees(self.labels).items():
                metrics = _read_process_metrics(process_id)
                if metrics is None:
                    continue
                cpu_s, working_set = metrics
                values[str(process_id)] = {
                    "label": label,
                    "cpu_s": cpu_s,
                    "working_set_bytes": working_set,
                }
            if values:
                self.samples.append({"timestamp": timestamp, "processes": values})
            self._stop.wait(self.interval_s)

    def report(self) -> dict[str, Any]:
        by_process: dict[str, list[tuple[float, float, int, str]]] = {}
        aggregate_peak = 0
        for sample in self.samples:
            aggregate_peak = max(
                aggregate_peak,
                sum(
                    int(value["working_set_bytes"])
                    for value in sample["processes"].values()
                ),
            )
            for process_id, value in sample["processes"].items():
                by_process.setdefault(process_id, []).append(
                    (
                        float(sample["timestamp"]),
                        float(value["cpu_s"]),
                        int(value["working_set_bytes"]),
                        str(value["label"]),
                    )
                )
        rows: list[dict[str, Any]] = []
        for process_id, values in by_process.items():
            first, last = values[0], values[-1]
            elapsed = last[0] - first[0]
            cpu_percent_one_core = (
                max(0.0, last[1] - first[1]) / elapsed * 100.0 if elapsed > 0 else 0.0
            )
            rows.append(
                {
                    "pid": int(process_id),
                    "label": values[-1][3],
                    "samples": len(values),
                    "average_cpu_percent_one_core": round(cpu_percent_one_core, 3),
                    "average_cpu_percent_system": round(
                        cpu_percent_one_core / max(1, os.cpu_count() or 1), 3
                    ),
                    "peak_working_set_mb": round(
                        max(value[2] for value in values) / (1024 * 1024), 3
                    ),
                    "mean_working_set_mb": round(
                        statistics.fmean(value[2] for value in values) / (1024 * 1024),
                        3,
                    ),
                }
            )
        return {
            "status": "measured" if rows else "unavailable",
            "sample_interval_s": self.interval_s,
            "sample_count": len(self.samples),
            "logical_cpu_count": os.cpu_count(),
            "aggregate_peak_working_set_mb": round(
                aggregate_peak / (1024 * 1024), 3
            ),
            "processes": sorted(rows, key=lambda item: (item["label"], item["pid"])),
        }


def _reserve_ports(count: int) -> list[int]:
    sockets: list[socket.socket] = []
    ports: list[int] = []
    try:
        for _ in range(count):
            handle = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            handle.bind(("127.0.0.1", 0))
            sockets.append(handle)
            ports.append(int(handle.getsockname()[1]))
    finally:
        for handle in sockets:
            handle.close()
    return ports


def _write_endpoints(path: Path) -> None:
    ports = _reserve_ports(6)
    apps = ("plc_app", "robot_app", "visual_app")
    command = {
        app: {
            "bind": f"tcp://127.0.0.1:{ports[index]}",
            "connect": f"tcp://127.0.0.1:{ports[index]}",
        }
        for index, app in enumerate(apps)
    }
    state = {
        app: {
            "bind": f"tcp://127.0.0.1:{ports[index + 3]}",
            "connect": f"tcp://127.0.0.1:{ports[index + 3]}",
        }
        for index, app in enumerate(apps)
    }
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "command": command,
                "state": state,
                "heartbeat_interval_ms": 250,
                "heartbeat_timeout_ms": 1200,
                "command_timeout_ms": 1000,
                "command_max_attempts": 3,
                "poll_interval_ms": 5,
                "dedup_cache_size": 4096,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _start_process(
    name: str,
    arguments: list[str],
    run_directory: Path,
    environment: dict[str, str],
    *,
    suffix: str = "",
) -> tuple[subprocess.Popen[bytes], Any, Any]:
    stdout = (run_directory / f"{name}{suffix}.out.log").open("wb")
    stderr = (run_directory / f"{name}{suffix}.err.log").open("wb")
    process = subprocess.Popen(
        [sys.executable, "-m", name, *arguments],
        cwd=PROJECT_ROOT,
        env=environment,
        stdout=stdout,
        stderr=stderr,
    )
    return process, stdout, stderr


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3.0)


def _iter_records(log_directory: Path) -> Iterable[dict[str, Any]]:
    for path in sorted(log_directory.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            value: Any = json.loads(line)
            if isinstance(value, dict):
                value["record_file"] = path.name
                yield value


def _robot_is_busy(log_directory: Path) -> bool:
    for record in _iter_records(log_directory):
        envelope = record.get("envelope", {})
        if (
            record.get("valid")
            and record.get("direction") == "outbound"
            and envelope.get("source") == "robot_app"
            and envelope.get("type") == "robot.execution_state"
            and envelope.get("payload", {}).get("state") == "Busy"
        ):
            return True
    return False


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * fraction)))
    return ordered[index]


def _analyse(log_directory: Path) -> dict[str, Any]:
    records = list(_iter_records(log_directory))
    valid = [record for record in records if record.get("valid")]
    outbound: dict[str, dict[str, Any]] = {}
    inbound: dict[str, list[dict[str, Any]]] = {}
    for record in valid:
        envelope = record["envelope"]
        message_id = str(envelope["message_id"])
        if record["direction"] == "outbound":
            current = outbound.get(message_id)
            if current is None or record["recorded_timestamp_ms"] < current["recorded_timestamp_ms"]:
                outbound[message_id] = record
        else:
            inbound.setdefault(message_id, []).append(record)

    latencies: list[float] = []
    for message_id, sent in outbound.items():
        received = inbound.get(message_id, [])
        if not received:
            continue
        first_received = min(item["recorded_timestamp_ms"] for item in received)
        latency = float(first_received - sent["recorded_timestamp_ms"])
        if latency >= 0.0:
            latencies.append(latency)

    milestones: dict[str, list[dict[str, Any]]] = {}
    relevant = {
        "scene.spawn_box",
        "sensor.height_detected",
        "sensor.loading_complete",
        "plc.sort_decision",
        "robot.start",
        "robot.command_ack",
        "sensor.target_reached",
        "cycle.complete",
        "system.fault",
        "system.reset",
    }
    seen_milestones: set[tuple[str, str, str]] = set()
    for record in sorted(outbound.values(), key=lambda item: item["recorded_timestamp_ms"]):
        envelope = record["envelope"]
        message_type = str(envelope["type"])
        payload = envelope["payload"]
        detail = ""
        if message_type == "robot.execution_state":
            state = str(payload["state"])
            if state not in {"Busy", "Done", "Fault"}:
                continue
            detail = state
        elif message_type == "robot.gripper_state":
            detail = str(payload["state"])
            if detail not in {"open", "closed"}:
                continue
        elif message_type not in relevant:
            continue
        trace_id = str(envelope["trace_id"])
        key = (trace_id, message_type, detail)
        if key in seen_milestones:
            continue
        seen_milestones.add(key)
        milestones.setdefault(trace_id, []).append(
            {
                "timestamp_ms": record["recorded_timestamp_ms"],
                "source": envelope["source"],
                "type": message_type,
                "detail": detail,
                "payload": payload,
            }
        )

    unique_outbound = list(outbound.values())
    state_frames = sum(
        1
        for item in unique_outbound
        if str(item["envelope"]["type"]).startswith("robot.")
    )
    return {
        "record_count": len(records),
        "valid_record_count": len(valid),
        "invalid_record_count": len(records) - len(valid),
        "unique_outbound_messages": len(outbound),
        "robot_state_frames": state_frames,
        "network_latency_ms": {
            "samples": len(latencies),
            "min": round(min(latencies), 3) if latencies else 0.0,
            "mean": round(statistics.fmean(latencies), 3) if latencies else 0.0,
            "p50": round(_percentile(latencies, 0.50), 3),
            "p95": round(_percentile(latencies, 0.95), 3),
            "max": round(max(latencies), 3) if latencies else 0.0,
        },
        "timelines": milestones,
    }


def _validate(
    scenario: Scenario, result: dict[str, Any], analysis: dict[str, Any]
) -> list[str]:
    errors: list[str] = []
    if result.get("status") != scenario.expected_status:
        errors.append(
            f"status={result.get('status')!r}, expected {scenario.expected_status!r}"
        )
    if scenario.restart_robot:
        observed = result.get("observed_fault_codes", [])
        if scenario.expected_fault not in observed:
            errors.append(f"restart did not observe {scenario.expected_fault}")
        if not result.get("recovered_after_fault"):
            errors.append("restart scenario did not perform manual recovery")
    elif scenario.expected_fault is not None and result.get("fault_code") != scenario.expected_fault:
        errors.append(
            f"fault_code={result.get('fault_code')!r}, expected {scenario.expected_fault!r}"
        )

    timelines = analysis["timelines"]
    trace_ids = result.get("trace_ids", [])
    if len(trace_ids) != len(set(trace_ids)):
        errors.append("trace_id values are not unique")
    completed = 0
    starts_per_trace: dict[str, int] = {}
    for trace_id in trace_ids:
        entries = timelines.get(trace_id, [])
        types = [entry["type"] for entry in entries]
        completed += types.count("cycle.complete")
        starts_per_trace[trace_id] = types.count("robot.start")
    if scenario.expected_status == "passed" and completed != scenario.cycles:
        errors.append(f"completed timeline count={completed}, expected {scenario.cycles}")
    if not scenario.restart_robot and scenario.expected_status == "passed":
        duplicates = [trace for trace, count in starts_per_trace.items() if count != 1]
        if duplicates:
            errors.append(f"robot.start count is not exactly one for traces: {duplicates}")

    if scenario.name in {"high_right", "low_left", "alternating_20"}:
        expected_directions = (
            ["right"]
            if scenario.name == "high_right"
            else ["left"]
            if scenario.name == "low_left"
            else ["right" if index % 2 == 0 else "left" for index in range(20)]
        )
        actual: list[str] = []
        for trace_id in trace_ids:
            decisions = [
                entry["payload"]["direction"]
                for entry in timelines.get(trace_id, [])
                if entry["type"] == "plc.sort_decision"
            ]
            if decisions:
                actual.append(str(decisions[0]))
        if actual != expected_directions:
            errors.append(f"directions={actual}, expected {expected_directions}")
    return errors


def run_scenario(
    scenario: Scenario,
    output_root: Path,
    speed: float,
    *,
    measure_resources: bool = False,
) -> dict[str, Any]:
    run_directory = output_root / scenario.name
    run_directory.mkdir(parents=True, exist_ok=True)
    messages = run_directory / "messages"
    messages.mkdir(parents=True, exist_ok=True)
    endpoints = run_directory / "endpoints.json"
    result_path = run_directory / "visual-result.json"
    _write_endpoints(endpoints)
    environment = dict(os.environ)
    environment.update(
        {
            "HEIGHT_SORT_ENDPOINTS_FILE": str(endpoints),
            "HEIGHT_SORT_LOG_DIRECTORY": str(messages),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
        }
    )
    duration = scenario.timeout_s
    handles: list[Any] = []
    processes: list[subprocess.Popen[bytes]] = []
    sampler = ResourceSampler() if measure_resources else None
    resource_report: dict[str, Any] = {"status": "disabled"}
    visual_arguments = [
        "--headless",
        "--duration",
        str(duration),
        "--scenario-cycles",
        str(scenario.cycles),
        "--box-mode",
        scenario.box_mode,
        "--fault-injection",
        scenario.visual_fault,
        "--sensor-delay-ms",
        str(scenario.sensor_delay_ms),
        "--simulation-speed",
        str(speed),
        "--result-file",
        str(result_path),
    ]
    if scenario.restart_robot:
        visual_arguments.append("--recover-after-fault")

    try:
        visual, *visual_handles = _start_process(
            "visual_app", visual_arguments, run_directory, environment
        )
        plc, *plc_handles = _start_process(
            "plc_app",
            ["--headless", "--duration", str(duration)],
            run_directory,
            environment,
        )
        robot, *robot_handles = _start_process(
            "robot_app",
            [
                "--headless",
                "--duration",
                str(duration),
                "--fault-injection",
                scenario.robot_fault,
                "--simulation-speed",
                str(speed),
            ],
            run_directory,
            environment,
        )
        processes.extend((visual, plc, robot))
        if sampler is not None:
            sampler.add("visual_app", visual)
            sampler.add("plc_app", plc)
            sampler.add("robot_app", robot)
            sampler.start()
        handles.extend((*visual_handles, *plc_handles, *robot_handles))

        if scenario.restart_robot:
            busy_deadline = time.monotonic() + min(30.0, duration / 2.0)
            while time.monotonic() < busy_deadline and visual.poll() is None:
                if _robot_is_busy(messages):
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("robot did not enter Busy before restart deadline")
            _stop_process(robot)
            for handle in robot_handles:
                handle.close()
            time.sleep(1.6)
            replacement, *replacement_handles = _start_process(
                "robot_app",
                [
                    "--headless",
                    "--duration",
                    str(duration),
                    "--simulation-speed",
                    str(speed),
                ],
                run_directory,
                environment,
                suffix="-restarted",
            )
            processes.append(replacement)
            if sampler is not None:
                sampler.add("robot_app_restarted", replacement)
            handles.extend(replacement_handles)

        try:
            visual.wait(timeout=duration + 5.0)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"visual scenario timed out after {duration}s")
    finally:
        if sampler is not None:
            resource_report = sampler.stop()
        for process in processes:
            _stop_process(process)
        for handle in handles:
            if not handle.closed:
                handle.close()

    if not result_path.exists():
        raise RuntimeError(f"visual process did not write {result_path}")
    result: Any = json.loads(result_path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise TypeError("visual result must be a JSON object")
    analysis = _analyse(messages)
    errors = _validate(scenario, result, analysis)
    report = {
        "scenario": asdict(scenario),
        "passed": not errors,
        "errors": errors,
        "result": result,
        "analysis": analysis,
        "resource_usage": resource_report,
        "process_exit_codes": [process.returncode for process in processes],
    }
    (run_directory / "scenario-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(prog="run_stage5_e2e")
    parser.add_argument(
        "--scenario",
        action="append",
        choices=tuple(SCENARIOS) + ("all",),
        help="scenario to run; repeatable; default is all",
    )
    parser.add_argument("--simulation-speed", type=float, default=6.0)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--measure-resources", action="store_true")
    args = parser.parse_args()
    if args.simulation_speed <= 0.0:
        parser.error("--simulation-speed must be positive")
    selected = args.scenario or ["all"]
    names = list(SCENARIOS) if "all" in selected else list(dict.fromkeys(selected))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    output_root = (
        args.output.resolve()
        if args.output is not None
        else PROJECT_ROOT / "logs" / "stage5" / f"acceptance-{stamp}"
    )
    output_root.mkdir(parents=True, exist_ok=True)
    reports: list[dict[str, Any]] = []
    started = time.perf_counter()
    for name in names:
        print(f"[stage5] running {name}", flush=True)
        try:
            report = run_scenario(
                SCENARIOS[name],
                output_root,
                args.simulation_speed,
                measure_resources=args.measure_resources,
            )
        except Exception as exc:
            report = {
                "scenario": asdict(SCENARIOS[name]),
                "passed": False,
                "errors": [f"{type(exc).__name__}: {exc}"],
            }
        reports.append(report)
        print(
            f"[stage5] {name}: {'PASS' if report['passed'] else 'FAIL'}",
            flush=True,
        )
    summary = {
        "status": "passed" if all(item["passed"] for item in reports) else "failed",
        "started_at": stamp,
        "elapsed_s": round(time.perf_counter() - started, 3),
        "scenario_count": len(reports),
        "passed_count": sum(bool(item["passed"]) for item in reports),
        "failed_count": sum(not bool(item["passed"]) for item in reports),
        "reports": reports,
    }
    summary_path = output_root / "stage5-summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({**summary, "reports": None}, ensure_ascii=False, sort_keys=True))
    print(f"[stage5] report: {summary_path}")
    return 0 if summary["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
