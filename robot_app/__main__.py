"""Stage-3 entry point for the independent robot process."""

from __future__ import annotations

import argparse

from robot_app.robot import RobotKinematics, load_robot_config
from robot_app.service import build_robot_controller, run_robot_auto_test, run_robot_headless
from robot_app.ui import run_robot_window
from shared.runtime import run_phase1_check


def main() -> int:
    parser = argparse.ArgumentParser(prog="robot_app")
    parser.add_argument("--check", action="store_true", help="validate Stage-3 robot setup")
    parser.add_argument("--headless", action="store_true", help="run robot service without Tk")
    parser.add_argument("--auto-test", action="store_true", help="run deterministic cycles without ZMQ or Tk")
    parser.add_argument("--cycles", type=int, default=20, help="number of --auto-test cycles")
    parser.add_argument("--duration", type=float, default=0.0, help="headless run seconds; 0 means until interrupted")
    parser.add_argument(
        "--fault-injection",
        choices=("none", "not_ready", "ik_failure", "collision"),
        default="none",
        help="Stage-5 deterministic fault scenario",
    )
    parser.add_argument("--simulation-speed", type=float, default=1.0)
    args = parser.parse_args()
    if args.check:
        controller = build_robot_controller()
        kinematics = RobotKinematics(load_robot_config())
        kinematics.forward(controller.config.home_joints)
        return run_phase1_check("robot_app", phase=3, status="communication_ready")
    if args.auto_test:
        return run_robot_auto_test(args.cycles)
    if args.headless:
        return run_robot_headless(
            args.duration,
            fault_injection=args.fault_injection,
            simulation_speed=args.simulation_speed,
        )
    return run_robot_window()


if __name__ == "__main__":
    raise SystemExit(main())
