"""Stage-2 entry point for the independent PLC process."""

from __future__ import annotations

import argparse

from plc_app.headless import run_plc_headless
from plc_app.plc import compile_st, ir_to_ladder, ladder_to_ir
from plc_app.ui import run_plc_window
from shared.config import PROJECT_ROOT
from shared.runtime import run_phase1_check


def main() -> int:
    parser = argparse.ArgumentParser(prog="plc_app")
    parser.add_argument("--check", action="store_true", help="validate Stage-2 PLC and communication setup")
    parser.add_argument("--headless", action="store_true", help="run PLC scanning without Tk")
    parser.add_argument("--duration", type=float, default=0.0, help="headless run seconds; 0 means until interrupted")
    args = parser.parse_args()
    if args.check:
        source = (PROJECT_ROOT / "plc_app" / "examples" / "height_sort.st").read_text(
            encoding="utf-8"
        )
        program = compile_st(source)
        ladder_to_ir(ir_to_ladder(program))
        return run_phase1_check("plc_app", phase=2, status="communication_ready")
    if args.headless:
        return run_plc_headless(args.duration)
    return run_plc_window()


if __name__ == "__main__":
    raise SystemExit(main())
