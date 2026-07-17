"""Stage-2 acceptance tests for the finite ST/ladder PLC engine."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from plc_app.plc import (
    PLCCompileError,
    PLCExecutor,
    PLCScanController,
    ScanState,
    compile_st,
    ir_to_ladder,
    ir_to_st,
    ladder_to_ir,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = PROJECT_ROOT / "plc_app" / "examples" / "height_sort.st"


def _public_values(executor: PLCExecutor) -> dict[str, Any]:
    snapshot = executor.snapshot()
    return {
        name: row.value
        for name, row in snapshot.variables.items()
        if not row.hidden
    }


class PLCLanguageTests(unittest.TestCase):
    def test_high_and_low_box_decisions(self) -> None:
        program = compile_st(EXAMPLE.read_text(encoding="utf-8"))
        high = PLCExecutor(program)
        high.set_inputs({"loading_complete": False, "robot_ready": True, "height_high": True})
        high.scan_once()
        high.set_input("loading_complete", True)
        high.scan_once()
        values = _public_values(high)
        self.assertEqual(values["program_no"], 1)
        self.assertTrue(values["sort_right"])
        self.assertFalse(values["sort_left"])
        self.assertTrue(values["start_robot"])

        low = PLCExecutor(program)
        low.set_inputs({"loading_complete": False, "robot_ready": True, "height_high": False})
        low.scan_once()
        low.set_input("loading_complete", True)
        low.scan_once()
        values = _public_values(low)
        self.assertEqual(values["program_no"], 2)
        self.assertTrue(values["sort_left"])
        self.assertFalse(values["sort_right"])

    def test_rising_and_falling_edges_fire_once(self) -> None:
        program = compile_st(
            """PROGRAM Edges
VAR_INPUT x : BOOL; END_VAR
VAR_OUTPUT rise : BOOL; fall : BOOL; END_VAR
rise := R_TRIG(x);
fall := F_TRIG(x);
END_PROGRAM
"""
        )
        executor = PLCExecutor(program)
        observed: list[tuple[bool, bool]] = []
        for value in (False, True, True, False, False):
            executor.set_input("x", value)
            executor.scan_once()
            snapshot = _public_values(executor)
            observed.append((snapshot["rise"], snapshot["fall"]))
        self.assertEqual(
            observed,
            [(False, False), (True, False), (False, False), (False, True), (False, False)],
        )

    def test_set_latches_and_reset_clears(self) -> None:
        executor = PLCExecutor(
            compile_st(
                """PROGRAM Latch
VAR_INPUT set_in : BOOL; reset_in : BOOL; END_VAR
VAR_OUTPUT latched : BOOL; END_VAR
IF set_in THEN SET latched; END_IF;
IF reset_in THEN RESET latched; END_IF;
END_PROGRAM
"""
            )
        )
        executor.set_inputs({"set_in": True, "reset_in": False})
        executor.scan_once()
        self.assertTrue(_public_values(executor)["latched"])
        executor.set_inputs({"set_in": False, "reset_in": False})
        executor.scan_once()
        self.assertTrue(_public_values(executor)["latched"])
        executor.set_input("reset_in", True)
        executor.scan_once()
        self.assertFalse(_public_values(executor)["latched"])

    def test_if_elsif_else_numeric_comparison_and_real_widening(self) -> None:
        executor = PLCExecutor(
            compile_st(
                """PROGRAM Select
VAR_INPUT value : INT; END_VAR
VAR_OUTPUT band : INT; copied : REAL; END_VAR
IF value > 10 THEN band := 2;
ELSIF value = 10 THEN band := 1;
ELSE band := 0;
END_IF;
copied := value;
END_PROGRAM
"""
            )
        )
        for value, expected in ((11, 2), (10, 1), (9, 0)):
            executor.set_input("value", value)
            executor.scan_once()
            values = _public_values(executor)
            self.assertEqual(values["band"], expected)
            self.assertEqual(values["copied"], float(value))

    def test_program_errors_include_line_and_column(self) -> None:
        source = """PROGRAM Broken
VAR_OUTPUT q : BOOL; END_VAR
q := 12;
END_PROGRAM
"""
        with self.assertRaises(PLCCompileError) as caught:
            compile_st(source)
        self.assertEqual(caught.exception.line, 3)
        self.assertGreater(caught.exception.column, 0)
        self.assertIn("BOOL", str(caught.exception))

        with self.assertRaises(PLCCompileError) as syntax_error:
            compile_st("PROGRAM X\nVAR q : BOOL; END_VAR\nIF q THEN\nEND_PROGRAM")
        self.assertGreater(syntax_error.exception.line, 0)
        self.assertGreater(syntax_error.exception.column, 0)

    def test_input_area_is_read_only_and_monitor_has_three_areas(self) -> None:
        with self.assertRaises(PLCCompileError):
            compile_st(
                """PROGRAM Bad
VAR_INPUT x : BOOL; END_VAR
x := TRUE;
END_PROGRAM
"""
            )
        executor = PLCExecutor(compile_st(EXAMPLE.read_text(encoding="utf-8")))
        areas = {row.area.value for row in executor.snapshot().variables.values()}
        self.assertEqual(areas, {"INPUT", "OUTPUT", "INTERNAL"})

    def test_scan_log_and_reset(self) -> None:
        program = compile_st(EXAMPLE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            log_path = Path(directory) / "scan.jsonl"
            executor = PLCExecutor(program, scan_log_path=log_path)
            executor.scan_once()
            executor.scan_once()
            self.assertEqual(executor.snapshot().scan_count, 2)
            records = [json.loads(line) for line in log_path.read_text("utf-8").splitlines()]
            self.assertEqual(len(records), 2)
            executor.reset()
            self.assertEqual(executor.snapshot().scan_count, 0)
            self.assertTrue(all(not bool(value) for value in executor.edge_memory.values()))
            executor.close()

    def test_fixed_cycle_run_pause_step_and_reset(self) -> None:
        executor = PLCExecutor(compile_st(EXAMPLE.read_text(encoding="utf-8")))
        controller = PLCScanController(executor, period_s=0.01)
        controller.start()
        try:
            controller.run()
            deadline = time.monotonic() + 1.0
            while executor.snapshot().scan_count < 3 and time.monotonic() < deadline:
                time.sleep(0.01)
            controller.pause()
            paused_count = executor.snapshot().scan_count
            time.sleep(0.05)
            self.assertLessEqual(executor.snapshot().scan_count, paused_count + 1)
            controller.step()
            deadline = time.monotonic() + 1.0
            while executor.snapshot().scan_count <= paused_count and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertGreater(executor.snapshot().scan_count, paused_count)
            controller.reset()
            self.assertEqual(executor.snapshot().scan_count, 0)
            self.assertEqual(controller.state, ScanState.PAUSED)
        finally:
            controller.stop()

    def test_st_ladder_st_round_trip_is_semantically_equivalent(self) -> None:
        source_program = compile_st(EXAMPLE.read_text(encoding="utf-8"))
        ladder = ir_to_ladder(source_program)
        ladder_json = ladder.to_json()
        restored_ladder = type(ladder).from_json(ladder_json)
        ladder_ir = ladder_to_ir(restored_ladder)
        generated_st = ir_to_st(ladder_ir)
        regenerated_ir = compile_st(generated_st)

        left = PLCExecutor(source_program)
        right = PLCExecutor(regenerated_ir)
        scans = [
            {"height_high": False, "loading_complete": False, "robot_ready": True},
            {"height_high": True, "loading_complete": True, "robot_ready": True},
            {"height_high": True, "loading_complete": True, "robot_ready": True},
            {"robot_done": True, "target_reached": False},
            {"robot_done": True, "target_reached": True},
        ]
        for inputs in scans:
            left.set_inputs(inputs)
            right.set_inputs(inputs)
            left.scan_once()
            right.scan_once()
            left_values = _public_values(left)
            right_values = _public_values(right)
            self.assertEqual(
                {name: left_values[name] for name in left_values},
                {name: right_values[name] for name in left_values},
            )

    def test_st_to_ladder_produces_supported_versioned_model(self) -> None:
        ladder = ir_to_ladder(compile_st(EXAMPLE.read_text(encoding="utf-8")))
        document = json.loads(ladder.to_json())
        self.assertEqual(document["schema_version"], "1.0")
        self.assertEqual(document["name"], "HeightSort")
        self.assertGreater(len(document["rungs"]), 0)
        self.assertTrue(
            any(item["output"].get("mode") == "SET" for item in document["rungs"])
        )
        self.assertTrue(
            any(item["output"].get("mode") == "RESET" for item in document["rungs"])
        )

    def test_ladder_to_st_produces_compilable_finite_st(self) -> None:
        ladder = ir_to_ladder(compile_st(EXAMPLE.read_text(encoding="utf-8")))
        generated = ir_to_st(ladder_to_ir(type(ladder).from_json(ladder.to_json())))
        regenerated = compile_st(generated)
        self.assertEqual(regenerated.name, "HeightSort")
        self.assertIn("R_TRIG", generated)
        self.assertIn("SET", generated)
        self.assertIn("RESET", generated)

    def test_ladder_st_ladder_round_trip_is_semantically_equivalent(self) -> None:
        initial_ladder = ir_to_ladder(compile_st(EXAMPLE.read_text(encoding="utf-8")))
        initial_ir = ladder_to_ir(initial_ladder)
        regenerated_ladder = ir_to_ladder(compile_st(ir_to_st(initial_ir)))
        regenerated_ir = ladder_to_ir(regenerated_ladder)
        observed_names = {
            declaration.name
            for declaration in compile_st(EXAMPLE.read_text(encoding="utf-8")).declarations
        }
        left = PLCExecutor(initial_ir)
        right = PLCExecutor(regenerated_ir)
        for inputs in (
            {"height_high": False, "loading_complete": False, "robot_ready": True},
            {"height_high": False, "loading_complete": True, "robot_ready": True},
            {"height_high": False, "loading_complete": True, "robot_ready": True},
            {"robot_done": True, "target_reached": True},
        ):
            left.set_inputs(inputs)
            right.set_inputs(inputs)
            left.scan_once()
            right.scan_once()
            self.assertEqual(
                {name: _public_values(left)[name] for name in observed_names},
                {name: _public_values(right)[name] for name in observed_names},
            )

    def test_cycle_requires_robot_done_and_target_reached(self) -> None:
        executor = PLCExecutor(compile_st(EXAMPLE.read_text(encoding="utf-8")))
        executor.set_inputs(
            {"loading_complete": False, "robot_ready": True, "height_high": True}
        )
        executor.scan_once()
        executor.set_input("loading_complete", True)
        executor.scan_once()
        executor.set_inputs({"robot_done": True, "target_reached": False})
        executor.scan_once()
        self.assertFalse(_public_values(executor)["cycle_complete"])
        executor.set_inputs({"robot_done": False, "target_reached": True})
        executor.scan_once()
        self.assertFalse(_public_values(executor)["cycle_complete"])
        executor.set_inputs({"robot_done": True, "target_reached": True})
        executor.scan_once()
        self.assertTrue(_public_values(executor)["cycle_complete"])


if __name__ == "__main__":
    unittest.main()
