"""Finite ladder model and lossless semantic conversion through PLC IR."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from typing import Any, TypeAlias, cast

from .model import (
    IRAssignment,
    IRBinary,
    IRBranch,
    IRCompare,
    IRDeclaration,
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
    EdgeKind,
    PLCType,
    VariableArea,
)


class CoilMode(str, Enum):
    NORMAL = "NORMAL"
    SET = "SET"
    RESET = "RESET"


@dataclass(frozen=True, slots=True)
class ConstantContact:
    value: bool


@dataclass(frozen=True, slots=True)
class Contact:
    variable: str
    normally_closed: bool = False


@dataclass(frozen=True, slots=True)
class CompareContact:
    operator: str
    left: IRExpression
    right: IRExpression
    negated: bool = False


@dataclass(frozen=True, slots=True)
class EdgeContact:
    kind: EdgeKind
    input_network: LadderNetwork
    slot_id: str
    negated: bool = False


@dataclass(frozen=True, slots=True)
class Series:
    items: tuple[LadderNetwork, ...]


@dataclass(frozen=True, slots=True)
class Parallel:
    branches: tuple[LadderNetwork, ...]


LadderNetwork: TypeAlias = ConstantContact | Contact | CompareContact | EdgeContact | Series | Parallel


@dataclass(frozen=True, slots=True)
class Coil:
    target: str
    mode: CoilMode = CoilMode.NORMAL


@dataclass(frozen=True, slots=True)
class MoveBlock:
    target: str
    expression: IRExpression


LadderOutput: TypeAlias = Coil | MoveBlock


@dataclass(frozen=True, slots=True)
class LadderRung:
    network: LadderNetwork
    output: LadderOutput
    comment: str = ""


@dataclass(frozen=True, slots=True)
class LadderProgram:
    name: str
    declarations: tuple[IRDeclaration, ...]
    rungs: tuple[LadderRung, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "name": self.name,
            "declarations": [
                {
                    "name": declaration.name,
                    "type": declaration.plc_type.value,
                    "area": declaration.area.value,
                    "hidden": declaration.hidden,
                }
                for declaration in self.declarations
            ],
            "rungs": [
                {
                    "network": _network_to_data(rung.network),
                    "output": _output_to_data(rung.output),
                    "comment": rung.comment,
                }
                for rung in self.rungs
            ],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2, sort_keys=True)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> LadderProgram:
        if value.get("schema_version") != "1.0":
            raise ValueError("Unsupported ladder schema_version")
        declarations = tuple(
            IRDeclaration(
                str(item["name"]),
                PLCType(str(item["type"])),
                VariableArea(str(item["area"])),
                bool(item.get("hidden", False)),
            )
            for item in value["declarations"]
        )
        rungs = tuple(
            LadderRung(
                _network_from_data(item["network"]),
                _output_from_data(item["output"]),
                str(item.get("comment", "")),
            )
            for item in value["rungs"]
        )
        return cls(str(value["name"]), declarations, rungs)

    @classmethod
    def from_json(cls, text: str) -> LadderProgram:
        value: Any = json.loads(text)
        if not isinstance(value, dict):
            raise ValueError("Ladder JSON must be an object")
        return cls.from_dict(value)


class LadderConversionError(ValueError):
    pass


def ir_to_ladder(program: IRProgram) -> LadderProgram:
    declarations = list(program.declarations)
    rungs: list[LadderRung] = []
    used_names = {declaration.key for declaration in declarations}
    guard_index = 0

    def new_guard(network: LadderNetwork, comment: str) -> Contact:
        nonlocal guard_index
        while True:
            name = f"__ld_guard_{guard_index}"
            guard_index += 1
            if name.casefold() not in used_names:
                break
        used_names.add(name.casefold())
        declarations.append(
            IRDeclaration(name, PLCType.BOOL, VariableArea.INTERNAL, hidden=True)
        )
        rungs.append(LadderRung(network, Coil(name), comment))
        return Contact(name)

    def lower_statements(
        statements: tuple[IRStatement, ...], enable: LadderNetwork
    ) -> None:
        for statement in statements:
            if isinstance(statement, IRAssignment):
                if _is_true(enable) and statement.expression.plc_type == PLCType.BOOL:
                    rungs.append(
                        LadderRung(_expression_to_network(statement.expression), Coil(statement.target))
                    )
                else:
                    rungs.append(LadderRung(enable, MoveBlock(statement.target, statement.expression)))
            elif isinstance(statement, IRSet):
                rungs.append(LadderRung(enable, Coil(statement.target, CoilMode.SET)))
            elif isinstance(statement, IRReset):
                rungs.append(LadderRung(enable, Coil(statement.target, CoilMode.RESET)))
            elif isinstance(statement, IRIf):
                previous_guards: list[Contact] = []
                for branch_number, branch in enumerate(statement.branches, start=1):
                    parts: list[LadderNetwork] = [enable]
                    parts.extend(Contact(item.variable, normally_closed=True) for item in previous_guards)
                    parts.append(_expression_to_network(branch.condition))
                    branch_guard = new_guard(
                        _series(parts), f"IF branch {branch_number} condition snapshot"
                    )
                    previous_guards.append(branch_guard)
                    lower_statements(branch.statements, branch_guard)
                if statement.else_statements:
                    else_parts: list[LadderNetwork] = [enable]
                    else_parts.extend(
                        Contact(item.variable, normally_closed=True) for item in previous_guards
                    )
                    else_guard = new_guard(_series(else_parts), "ELSE condition snapshot")
                    lower_statements(statement.else_statements, else_guard)
            else:
                raise LadderConversionError(f"Unsupported IR statement {statement!r}")

    lower_statements(program.statements, ConstantContact(True))
    return LadderProgram(program.name, tuple(declarations), tuple(rungs))


def ladder_to_ir(program: LadderProgram) -> IRProgram:
    symbols = {declaration.key: declaration for declaration in program.declarations}
    statements: list[IRStatement] = []
    for rung in program.rungs:
        condition = _network_to_expression(rung.network, symbols)
        output = rung.output
        if isinstance(output, Coil) and output.mode == CoilMode.NORMAL:
            target = _target(symbols, output.target)
            if target.plc_type != PLCType.BOOL:
                raise LadderConversionError("NORMAL coil target must be BOOL")
            statements.append(IRAssignment(target.name, condition))
        else:
            if isinstance(output, Coil):
                target = _target(symbols, output.target)
                if target.plc_type != PLCType.BOOL:
                    raise LadderConversionError("SET/RESET coil target must be BOOL")
                action: IRStatement = (
                    IRSet(target.name) if output.mode == CoilMode.SET else IRReset(target.name)
                )
            else:
                target = _target(symbols, output.target)
                if target.plc_type != output.expression.plc_type and not (
                    target.plc_type == PLCType.REAL
                    and output.expression.plc_type == PLCType.INT
                ):
                    raise LadderConversionError("MOVE source and target types are incompatible")
                action = IRAssignment(target.name, output.expression)
            statements.append(IRIf((IRBranch(condition, (action,)),), ()))
    return IRProgram(program.name, program.declarations, tuple(statements))


def _target(symbols: dict[str, IRDeclaration], name: str) -> IRDeclaration:
    target = symbols.get(name.casefold())
    if target is None:
        raise LadderConversionError(f"Unknown ladder output variable {name}")
    if target.area == VariableArea.INPUT:
        raise LadderConversionError(f"Cannot write input variable {name}")
    return target


def _expression_to_network(expression: IRExpression) -> LadderNetwork:
    if isinstance(expression, IRLiteral) and expression.plc_type == PLCType.BOOL:
        return ConstantContact(bool(expression.value))
    if isinstance(expression, IRVariable) and expression.plc_type == PLCType.BOOL:
        return Contact(expression.name)
    if isinstance(expression, IRUnary) and expression.operator == "NOT":
        return _negate(_expression_to_network(expression.operand))
    if isinstance(expression, IRBinary):
        left = _expression_to_network(expression.left)
        right = _expression_to_network(expression.right)
        return _series((left, right)) if expression.operator == "AND" else _parallel((left, right))
    if isinstance(expression, IRCompare):
        return CompareContact(expression.operator, expression.left, expression.right)
    if isinstance(expression, IREdge):
        return EdgeContact(
            expression.kind,
            _expression_to_network(expression.operand),
            expression.slot_id,
        )
    raise LadderConversionError(
        f"Expression {expression!r} cannot be represented as a ladder contact network"
    )


def _network_to_expression(
    network: LadderNetwork, symbols: dict[str, IRDeclaration]
) -> IRExpression:
    if isinstance(network, ConstantContact):
        return IRLiteral(network.value, PLCType.BOOL)
    if isinstance(network, Contact):
        declaration = symbols.get(network.variable.casefold())
        if declaration is None or declaration.plc_type != PLCType.BOOL:
            raise LadderConversionError(f"Contact {network.variable} must reference BOOL")
        expression: IRExpression = IRVariable(declaration.name, PLCType.BOOL)
        return IRUnary("NOT", expression, PLCType.BOOL) if network.normally_closed else expression
    if isinstance(network, CompareContact):
        expression = IRCompare(network.operator, network.left, network.right)
        return IRUnary("NOT", expression, PLCType.BOOL) if network.negated else expression
    if isinstance(network, EdgeContact):
        expression = IREdge(
            network.kind,
            _network_to_expression(network.input_network, symbols),
            network.slot_id,
        )
        return IRUnary("NOT", expression, PLCType.BOOL) if network.negated else expression
    if isinstance(network, Series):
        if not network.items:
            return IRLiteral(True, PLCType.BOOL)
        expression = _network_to_expression(network.items[0], symbols)
        for item in network.items[1:]:
            expression = IRBinary(
                "AND", expression, _network_to_expression(item, symbols), PLCType.BOOL
            )
        return expression
    if isinstance(network, Parallel):
        if not network.branches:
            return IRLiteral(False, PLCType.BOOL)
        expression = _network_to_expression(network.branches[0], symbols)
        for item in network.branches[1:]:
            expression = IRBinary(
                "OR", expression, _network_to_expression(item, symbols), PLCType.BOOL
            )
        return expression
    raise LadderConversionError(f"Unsupported ladder network {network!r}")


def _negate(network: LadderNetwork) -> LadderNetwork:
    if isinstance(network, ConstantContact):
        return ConstantContact(not network.value)
    if isinstance(network, Contact):
        return Contact(network.variable, not network.normally_closed)
    if isinstance(network, CompareContact):
        return CompareContact(network.operator, network.left, network.right, not network.negated)
    if isinstance(network, EdgeContact):
        return EdgeContact(network.kind, network.input_network, network.slot_id, not network.negated)
    if isinstance(network, Series):
        return _parallel(tuple(_negate(item) for item in network.items))
    if isinstance(network, Parallel):
        return _series(tuple(_negate(item) for item in network.branches))
    raise LadderConversionError(f"Cannot negate {network!r}")


def _series(items: tuple[LadderNetwork, ...] | list[LadderNetwork]) -> LadderNetwork:
    flattened: list[LadderNetwork] = []
    for item in items:
        if isinstance(item, ConstantContact):
            if not item.value:
                return ConstantContact(False)
            continue
        if isinstance(item, Series):
            flattened.extend(item.items)
        else:
            flattened.append(item)
    if not flattened:
        return ConstantContact(True)
    if len(flattened) == 1:
        return flattened[0]
    return Series(tuple(flattened))


def _parallel(items: tuple[LadderNetwork, ...] | list[LadderNetwork]) -> LadderNetwork:
    flattened: list[LadderNetwork] = []
    for item in items:
        if isinstance(item, ConstantContact):
            if item.value:
                return ConstantContact(True)
            continue
        if isinstance(item, Parallel):
            flattened.extend(item.branches)
        else:
            flattened.append(item)
    if not flattened:
        return ConstantContact(False)
    if len(flattened) == 1:
        return flattened[0]
    return Parallel(tuple(flattened))


def _is_true(network: LadderNetwork) -> bool:
    return isinstance(network, ConstantContact) and network.value


def _expression_to_data(expression: IRExpression) -> dict[str, Any]:
    if isinstance(expression, IRLiteral):
        return {"kind": "literal", "type": expression.plc_type.value, "value": expression.value}
    if isinstance(expression, IRVariable):
        return {"kind": "variable", "type": expression.plc_type.value, "name": expression.name}
    if isinstance(expression, IRUnary):
        return {"kind": "unary", "operator": expression.operator, "operand": _expression_to_data(expression.operand)}
    if isinstance(expression, IRBinary):
        return {"kind": "binary", "operator": expression.operator, "left": _expression_to_data(expression.left), "right": _expression_to_data(expression.right)}
    if isinstance(expression, IRCompare):
        return {"kind": "compare", "operator": expression.operator, "left": _expression_to_data(expression.left), "right": _expression_to_data(expression.right)}
    if isinstance(expression, IREdge):
        return {"kind": "edge", "edge": expression.kind.value, "slot_id": expression.slot_id, "operand": _expression_to_data(expression.operand)}
    raise LadderConversionError(f"Cannot serialize expression {expression!r}")


def _expression_from_data(value: dict[str, Any]) -> IRExpression:
    kind = value["kind"]
    if kind == "literal":
        return IRLiteral(value["value"], PLCType(value["type"]))
    if kind == "variable":
        return IRVariable(str(value["name"]), PLCType(value["type"]))
    if kind == "unary":
        return IRUnary(str(value["operator"]), _expression_from_data(value["operand"]), PLCType.BOOL)
    if kind == "binary":
        return IRBinary(str(value["operator"]), _expression_from_data(value["left"]), _expression_from_data(value["right"]), PLCType.BOOL)
    if kind == "compare":
        return IRCompare(str(value["operator"]), _expression_from_data(value["left"]), _expression_from_data(value["right"]))
    if kind == "edge":
        return IREdge(EdgeKind(str(value["edge"])), _expression_from_data(value["operand"]), str(value["slot_id"]))
    raise LadderConversionError(f"Unknown expression kind {kind}")


def _network_to_data(network: LadderNetwork) -> dict[str, Any]:
    if isinstance(network, ConstantContact):
        return {"kind": "constant", "value": network.value}
    if isinstance(network, Contact):
        return {"kind": "contact", "variable": network.variable, "normally_closed": network.normally_closed}
    if isinstance(network, CompareContact):
        return {"kind": "compare_contact", "operator": network.operator, "left": _expression_to_data(network.left), "right": _expression_to_data(network.right), "negated": network.negated}
    if isinstance(network, EdgeContact):
        return {"kind": "edge_contact", "edge": network.kind.value, "slot_id": network.slot_id, "negated": network.negated, "input": _network_to_data(network.input_network)}
    if isinstance(network, Series):
        return {"kind": "series", "items": [_network_to_data(item) for item in network.items]}
    if isinstance(network, Parallel):
        return {"kind": "parallel", "branches": [_network_to_data(item) for item in network.branches]}
    raise LadderConversionError(f"Cannot serialize network {network!r}")


def _network_from_data(value: dict[str, Any]) -> LadderNetwork:
    kind = value["kind"]
    if kind == "constant":
        return ConstantContact(bool(value["value"]))
    if kind == "contact":
        return Contact(str(value["variable"]), bool(value.get("normally_closed", False)))
    if kind == "compare_contact":
        return CompareContact(str(value["operator"]), _expression_from_data(value["left"]), _expression_from_data(value["right"]), bool(value.get("negated", False)))
    if kind == "edge_contact":
        return EdgeContact(EdgeKind(str(value["edge"])), _network_from_data(value["input"]), str(value["slot_id"]), bool(value.get("negated", False)))
    if kind == "series":
        return Series(tuple(_network_from_data(item) for item in value["items"]))
    if kind == "parallel":
        return Parallel(tuple(_network_from_data(item) for item in value["branches"]))
    raise LadderConversionError(f"Unknown network kind {kind}")


def _output_to_data(output: LadderOutput) -> dict[str, Any]:
    if isinstance(output, Coil):
        return {"kind": "coil", "target": output.target, "mode": output.mode.value}
    return {"kind": "move", "target": output.target, "expression": _expression_to_data(output.expression)}


def _output_from_data(value: dict[str, Any]) -> LadderOutput:
    if value["kind"] == "coil":
        return Coil(str(value["target"]), CoilMode(str(value["mode"])))
    if value["kind"] == "move":
        return MoveBlock(str(value["target"]), _expression_from_data(value["expression"]))
    raise LadderConversionError(f"Unknown output kind {value['kind']}")

