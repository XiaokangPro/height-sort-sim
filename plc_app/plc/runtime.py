"""Deterministic PLC memory image, scan executor, controller, and scan log."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, TextIO

from .model import (
    IRAssignment,
    IRBinary,
    IRCompare,
    IREdge,
    IRExpression,
    IRIf,
    IRLiteral,
    IRProgram,
    IRReset,
    IRSet,
    IRStatement,
    IRUnary,
    IRVariable,
    PLCType,
    VariableArea,
)

PLCValue = bool | int | float


class PLCExecutionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class VariableSnapshot:
    name: str
    plc_type: PLCType
    area: VariableArea
    value: PLCValue
    hidden: bool


@dataclass(frozen=True, slots=True)
class ExecutorSnapshot:
    scan_count: int
    last_scan_duration_ms: float
    variables: Mapping[str, VariableSnapshot]


class ScanState(str, Enum):
    STOPPED = "STOPPED"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    FAULT = "FAULT"


def _default_value(plc_type: PLCType) -> PLCValue:
    if plc_type == PLCType.BOOL:
        return False
    if plc_type == PLCType.INT:
        return 0
    return 0.0


class PLCExecutor:
    def __init__(self, program: IRProgram, scan_log_path: Path | None = None) -> None:
        self.program = program
        self._symbols = program.symbols
        self._values = {key: _default_value(item.plc_type) for key, item in self._symbols.items()}
        self._pending_inputs = {
            key: self._values[key]
            for key, item in self._symbols.items()
            if item.area == VariableArea.INPUT
        }
        self._edge_memory: dict[str, bool] = {}
        self._scan_count = 0
        self._last_scan_duration_ms = 0.0
        self._lock = threading.RLock()
        self._scan_log_path = scan_log_path
        self._scan_log: TextIO | None = None
        if scan_log_path is not None:
            scan_log_path.parent.mkdir(parents=True, exist_ok=True)
            self._scan_log = scan_log_path.open("a", encoding="utf-8", buffering=1)

    @property
    def edge_memory(self) -> dict[str, bool]:
        with self._lock:
            return dict(self._edge_memory)

    def set_input(self, name: str, value: PLCValue) -> None:
        key = name.casefold()
        with self._lock:
            declaration = self._symbols.get(key)
            if declaration is None:
                raise KeyError(f"Unknown PLC variable: {name}")
            if declaration.area != VariableArea.INPUT:
                raise ValueError(f"Variable {declaration.name} is not in INPUT area")
            self._pending_inputs[key] = self._coerce(value, declaration.plc_type)

    def set_inputs(self, values: Mapping[str, PLCValue]) -> None:
        for name, value in values.items():
            self.set_input(name, value)

    def scan_once(self) -> ExecutorSnapshot:
        started = time.perf_counter()
        with self._lock:
            for key, value in self._pending_inputs.items():
                self._values[key] = value
            for statement in self.program.statements:
                self._execute(statement)
            self._scan_count += 1
            self._last_scan_duration_ms = (time.perf_counter() - started) * 1000.0
            snapshot = self._snapshot_unlocked()
            self._write_scan_log(snapshot)
            return snapshot

    def snapshot(self) -> ExecutorSnapshot:
        with self._lock:
            return self._snapshot_unlocked()

    def reset(self) -> None:
        with self._lock:
            for key, declaration in self._symbols.items():
                value = _default_value(declaration.plc_type)
                self._values[key] = value
                if declaration.area == VariableArea.INPUT:
                    self._pending_inputs[key] = value
            self._edge_memory.clear()
            self._scan_count = 0
            self._last_scan_duration_ms = 0.0

    def close(self) -> None:
        with self._lock:
            if self._scan_log is not None and not self._scan_log.closed:
                self._scan_log.close()

    def _execute(self, statement: IRStatement) -> None:
        if isinstance(statement, IRAssignment):
            declaration = self._symbols[statement.target.casefold()]
            self._values[declaration.key] = self._coerce(
                self._evaluate(statement.expression), declaration.plc_type
            )
            return
        if isinstance(statement, IRSet):
            self._values[statement.target.casefold()] = True
            return
        if isinstance(statement, IRReset):
            self._values[statement.target.casefold()] = False
            return
        if isinstance(statement, IRIf):
            for branch in statement.branches:
                if bool(self._evaluate(branch.condition)):
                    for child in branch.statements:
                        self._execute(child)
                    return
            for child in statement.else_statements:
                self._execute(child)
            return
        raise PLCExecutionError(f"Unsupported IR statement: {statement!r}")

    def _evaluate(self, expression: IRExpression) -> PLCValue:
        if isinstance(expression, IRLiteral):
            return expression.value
        if isinstance(expression, IRVariable):
            return self._values[expression.name.casefold()]
        if isinstance(expression, IRUnary):
            return not bool(self._evaluate(expression.operand))
        if isinstance(expression, IRBinary):
            left = bool(self._evaluate(expression.left))
            if expression.operator == "AND":
                return left and bool(self._evaluate(expression.right))
            return left or bool(self._evaluate(expression.right))
        if isinstance(expression, IRCompare):
            left = self._evaluate(expression.left)
            right = self._evaluate(expression.right)
            if expression.operator == "=":
                return left == right
            if expression.operator == "<>":
                return left != right
            if expression.operator == "<":
                return left < right
            if expression.operator == "<=":
                return left <= right
            if expression.operator == ">":
                return left > right
            if expression.operator == ">=":
                return left >= right
            raise PLCExecutionError(f"Unsupported comparison: {expression.operator}")
        if isinstance(expression, IREdge):
            current = bool(self._evaluate(expression.operand))
            previous = self._edge_memory.get(expression.slot_id, False)
            self._edge_memory[expression.slot_id] = current
            if expression.kind.value == "R_TRIG":
                return current and not previous
            return previous and not current
        raise PLCExecutionError(f"Unsupported IR expression: {expression!r}")

    def _snapshot_unlocked(self) -> ExecutorSnapshot:
        variables = {
            declaration.name: VariableSnapshot(
                declaration.name,
                declaration.plc_type,
                declaration.area,
                self._values[key],
                declaration.hidden,
            )
            for key, declaration in self._symbols.items()
        }
        return ExecutorSnapshot(self._scan_count, self._last_scan_duration_ms, variables)

    def _write_scan_log(self, snapshot: ExecutorSnapshot) -> None:
        if self._scan_log is None:
            return
        grouped: dict[str, dict[str, PLCValue]] = {
            area.value: {} for area in VariableArea
        }
        for variable in snapshot.variables.values():
            grouped[variable.area.value][variable.name] = variable.value
        record: dict[str, Any] = {
            "timestamp_ms": time.time_ns() // 1_000_000,
            "scan_count": snapshot.scan_count,
            "duration_ms": snapshot.last_scan_duration_ms,
            "areas": grouped,
        }
        self._scan_log.write(
            json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            + "\n"
        )

    @staticmethod
    def _coerce(value: PLCValue, plc_type: PLCType) -> PLCValue:
        if plc_type == PLCType.BOOL:
            if type(value) is not bool:
                raise TypeError(f"Expected BOOL, got {type(value).__name__}")
            return value
        if plc_type == PLCType.INT:
            if type(value) is not int:
                raise TypeError(f"Expected INT, got {type(value).__name__}")
            return value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"Expected REAL, got {type(value).__name__}")
        return float(value)


class PLCScanController:
    def __init__(self, executor: PLCExecutor, period_s: float) -> None:
        if period_s <= 0:
            raise ValueError("Scan period must be positive")
        self.executor = executor
        self.period_s = period_s
        self._state = ScanState.STOPPED
        self._steps = 0
        self._stop = False
        self._condition = threading.Condition()
        self._thread: threading.Thread | None = None
        self.last_error = ""

    @property
    def state(self) -> ScanState:
        with self._condition:
            return self._state

    def start(self) -> None:
        with self._condition:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop = False
            self._state = ScanState.PAUSED
            self._thread = threading.Thread(target=self._loop, name="plc-scan", daemon=False)
            self._thread.start()

    def run(self) -> None:
        with self._condition:
            if self._state == ScanState.STOPPED:
                raise RuntimeError("Controller has not been started")
            self._state = ScanState.RUNNING
            self._condition.notify_all()

    def pause(self) -> None:
        with self._condition:
            if self._state not in (ScanState.STOPPED, ScanState.FAULT):
                self._state = ScanState.PAUSED
            self._condition.notify_all()

    def step(self) -> None:
        with self._condition:
            if self._state != ScanState.PAUSED:
                raise RuntimeError("Single step requires PAUSED state")
            self._steps += 1
            self._condition.notify_all()

    def reset(self) -> None:
        self.pause()
        self.executor.reset()
        with self._condition:
            self._steps = 0
            self.last_error = ""
            if self._state != ScanState.STOPPED:
                self._state = ScanState.PAUSED

    def stop(self, timeout_s: float = 5.0) -> None:
        with self._condition:
            self._stop = True
            self._condition.notify_all()
        if self._thread is not None:
            self._thread.join(timeout_s)
            if self._thread.is_alive():
                raise TimeoutError("PLC scan thread did not stop")
        with self._condition:
            self._state = ScanState.STOPPED
        self.executor.close()

    def _loop(self) -> None:
        next_deadline = time.monotonic()
        while True:
            with self._condition:
                while not self._stop and self._state != ScanState.RUNNING and self._steps == 0:
                    self._condition.wait()
                if self._stop:
                    return
                single_step = self._state != ScanState.RUNNING
                if single_step:
                    self._steps -= 1
            try:
                self.executor.scan_once()
            except Exception as exc:
                with self._condition:
                    self.last_error = str(exc)
                    self._state = ScanState.FAULT
                continue
            if single_step:
                continue
            next_deadline = max(next_deadline + self.period_s, time.monotonic())
            with self._condition:
                if self._state == ScanState.RUNNING and not self._stop:
                    self._condition.wait(timeout=max(0.0, next_deadline - time.monotonic()))
