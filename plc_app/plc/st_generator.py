"""Generate canonical finite ST from the common PLC IR."""

from __future__ import annotations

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


def ir_to_st(program: IRProgram) -> str:
    lines = [f"PROGRAM {program.name}"]
    section_names = {
        VariableArea.INPUT: "VAR_INPUT",
        VariableArea.OUTPUT: "VAR_OUTPUT",
        VariableArea.INTERNAL: "VAR",
    }
    for area in (VariableArea.INPUT, VariableArea.OUTPUT, VariableArea.INTERNAL):
        declarations = [item for item in program.declarations if item.area == area]
        if not declarations:
            continue
        lines.append(section_names[area])
        for declaration in declarations:
            lines.append(f"  {declaration.name} : {declaration.plc_type.value};")
        lines.append("END_VAR")
    if program.statements:
        lines.append("")
    for statement in program.statements:
        lines.extend(_statement_lines(statement, 0))
    lines.append("END_PROGRAM")
    return "\n".join(lines) + "\n"


def _statement_lines(statement: IRStatement, indent: int) -> list[str]:
    prefix = "  " * indent
    if isinstance(statement, IRAssignment):
        return [f"{prefix}{statement.target} := {_expression_text(statement.expression)};"]
    if isinstance(statement, IRSet):
        return [f"{prefix}SET {statement.target};"]
    if isinstance(statement, IRReset):
        return [f"{prefix}RESET {statement.target};"]
    if isinstance(statement, IRIf):
        lines: list[str] = []
        for index, branch in enumerate(statement.branches):
            keyword = "IF" if index == 0 else "ELSIF"
            lines.append(f"{prefix}{keyword} {_expression_text(branch.condition)} THEN")
            for child in branch.statements:
                lines.extend(_statement_lines(child, indent + 1))
        if statement.else_statements:
            lines.append(f"{prefix}ELSE")
            for child in statement.else_statements:
                lines.extend(_statement_lines(child, indent + 1))
        lines.append(f"{prefix}END_IF;")
        return lines
    raise ValueError(f"Unsupported IR statement {statement!r}")


def _expression_text(expression: IRExpression) -> str:
    if isinstance(expression, IRLiteral):
        if expression.plc_type == PLCType.BOOL:
            return "TRUE" if bool(expression.value) else "FALSE"
        if expression.plc_type == PLCType.REAL:
            value = repr(float(expression.value))
            return value if "." in value or "e" in value.lower() else value + ".0"
        return str(int(expression.value))
    if isinstance(expression, IRVariable):
        return expression.name
    if isinstance(expression, IRUnary):
        return f"NOT ({_expression_text(expression.operand)})"
    if isinstance(expression, IRBinary):
        return (
            f"({_expression_text(expression.left)} {expression.operator} "
            f"{_expression_text(expression.right)})"
        )
    if isinstance(expression, IRCompare):
        return (
            f"({_expression_text(expression.left)} {expression.operator} "
            f"{_expression_text(expression.right)})"
        )
    if isinstance(expression, IREdge):
        return f"{expression.kind.value}({_expression_text(expression.operand)})"
    raise ValueError(f"Unsupported IR expression {expression!r}")

