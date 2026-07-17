"""Headless Stage-2 PLC process."""

from __future__ import annotations

import time

from plc_app.service import PLCApplicationService
from shared.communication import CommunicationNode, NodeSettings
from shared.config import PROJECT_ROOT, load_json_config
from shared.logging import configure_json_logging


def run_plc_headless(duration_s: float = 0.0) -> int:
    runtime = load_json_config("config/runtime.json")
    node = CommunicationNode(
        NodeSettings.from_project_config("plc_app"), configure_json_logging("plc_app")
    )
    node.start()
    service = PLCApplicationService.from_st_file(
        node,
        PROJECT_ROOT / "plc_app" / "examples" / "height_sort.st",
        scan_period_s=float(runtime["plc_scan_period_ms"]) / 1000.0,
        scan_log_path=PROJECT_ROOT / "logs" / "plc_scans" / f"headless-{time.time_ns()}.jsonl",
        automatic_cycle_reset=True,
        fault_timeout_s=float(runtime["plc_fault_timeout_s"]),
    )
    service.start(running=True)
    started = time.monotonic()
    try:
        while duration_s <= 0 or time.monotonic() - started < duration_s:
            service.process_network()
            service.dispatch_outputs()
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass
    finally:
        service.close()
        node.stop()
    return 0
