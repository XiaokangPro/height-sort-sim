"""Entry point for the independent Stage-4 visualization process."""

from __future__ import annotations

import argparse
from pathlib import Path

from shared.runtime import run_phase1_check
from visual_app.service import run_visual_auto_test, run_visual_headless


def main() -> int:
    parser = argparse.ArgumentParser(prog="visual_app")
    parser.add_argument("--check", action="store_true", help="validate shared communication setup")
    parser.add_argument("--headless", action="store_true", help="run Stage-4 scene and communication without a window")
    parser.add_argument("--auto-test", action="store_true", help="run deterministic alternating box cycles")
    parser.add_argument("--cycles", type=int, default=20, help="cycle count for --auto-test")
    parser.add_argument("--duration", type=float, default=0.0, help="headless run seconds; 0 means until interrupted")
    parser.add_argument("--scenario-cycles", type=int, default=0, help="run real-process Stage-5 cycles")
    parser.add_argument(
        "--box-mode",
        choices=("high", "low", "alternating"),
        default="alternating",
    )
    parser.add_argument(
        "--fault-injection",
        choices=("none", "box_drop", "target_missing"),
        default="none",
    )
    parser.add_argument("--sensor-delay-ms", type=float, default=0.0)
    parser.add_argument("--simulation-speed", type=float, default=1.0)
    parser.add_argument("--result-file", type=Path)
    parser.add_argument("--recover-after-fault", action="store_true")
    args = parser.parse_args()
    if args.check:
        return run_phase1_check("visual_app")
    if args.auto_test:
        return run_visual_auto_test(args.cycles)
    if args.headless:
        return run_visual_headless(
            args.duration,
            cycles=args.scenario_cycles,
            box_mode=args.box_mode,
            fault_injection=args.fault_injection,
            sensor_delay_s=args.sensor_delay_ms / 1000.0,
            simulation_speed=args.simulation_speed,
            result_file=args.result_file,
            recover_after_fault=args.recover_after_fault,
        )
    from visual_app.ui import run_visual_window

    return run_visual_window()


if __name__ == "__main__":
    raise SystemExit(main())
