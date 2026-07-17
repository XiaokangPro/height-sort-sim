"""AST type checking and lowering into the sole executable PLC IR."""

from __future__ import annotations

from .model import (
    AstAssignment,
    AstBinary,
    AstCompare,
    AstEdgeCall,
    AstExpression,
    AstIf,
    AstLiteral,
    AstReset,
    AstSet,
    AstStatement,
    AstUnary,
    AstVariable,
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
    PLCType,
    ProgramAst,
    SourceSpan,
    VariableArea,
)
from .parser import PLCParseError, parse_st


class PLCCompileError(ValueError):
    def __init__(self, message: str, line: int, column: int) -> None:
        super().__init__(message)
        self.line = line
        self.column = column

    def __str__(self) -> str:
        return f"line {self.line}, column {self.column}: {super().__str__()}"


class _Compiler:
    def __init__(self, ast: ProgramAst) -> None:
        self.ast = ast
        self.symbols: dict[str, IRDeclaration] = {}
        self.edge_index = 0

    def compile(self) -> IRProgram:
        declarations: list[IRDeclaration] = []
        for declaration in self.ast.declarations:
            key = declaration.name.casefold()
            if key in self.symbols:
                self._error(f"duplicate variable {declaration.name}", declaration.span)
            lowered = IRDeclaration(declaration.name, declaration.plc_type, declaration.area)
            self.symbols[key] = lowered
            declarations.append(lowered)
        statements = tuple(self._statement(statement) for statement in self.ast.statements)
        return IRProgram(self.ast.name, tuple(declarations), statements)

    def _declaration(self, name: str, span: SourceSpan) -> IRDeclaration:
        declaration = self.symbols.get(name.casefold())
        if declaration is None:
            self._error(f"unknown variable {name}", span)
        return declaration

    def _statement(self, statement: AstStatement) -> IRStatement:
        if isinstance(statement, AstAssignment):
            target = self._declaration(statement.target, statement.span)
            self._require_writable(target, statement.span)
            expression = self._expression(statement.expression)
            if target.plc_type != expression.plc_type and not (
                target.plc_type == PLCType.REAL and expression.plc_type == PLCType.INT
            ):
                self._error(
                    f"cannot assign {expression.plc_type.value} to {target.plc_type.value} {target.name}",
                    statement.span,
                )
            return IRAssignment(target.name, expression, statement.span)
        if isinstance(statement, (AstSet, AstReset)):
            target = self._declaration(statement.target, statement.span)
            self._require_writable(target, statement.span)
            if target.plc_type != PLCType.BOOL:
                self._error(f"SET/RESET requires BOOL target {target.name}", statement.span)
            if isinstance(statement, AstSet):
                return IRSet(target.name, statement.span)
            return IRReset(target.name, statement.span)
        if isinstance(statement, AstIf):
            branches: list[IRBranch] = []
            for branch in statement.branches:
                condition = self._expression(branch.condition)
                if condition.plc_type != PLCType.BOOL:
                    self._error("IF condition must be BOOL", branch.span)
                branches.append(
                    IRBranch(condition, tuple(self._statement(item) for item in branch.statements))
                )
            return IRIf(
                tuple(branches),
                tuple(self._statement(item) for item in statement.else_statements),
                statement.span,
            )
        raise AssertionError(f"Unhandled statement: {statement!r}")

    def _expression(self, expression: AstExpression) -> IRExpression:
        if isinstance(expression, AstLiteral):
            return IRLiteral(expression.value, expression.plc_type)
        if isinstance(expression, AstVariable):
            declaration = self._declaration(expression.name, expression.span)
            return IRVariable(declaration.name, declaration.plc_type)
        if isinstance(expression, AstUnary):
            operand = self._expression(expression.operand)
            if operand.plc_type != PLCType.BOOL:
                self._error("NOT requires BOOL operand", expression.span)
            return IRUnary("NOT", operand, PLCType.BOOL)
        if isinstance(expression, AstBinary):
            left = self._expression(expression.left)
            right = self._expression(expression.right)
            if left.plc_type != PLCType.BOOL or right.plc_type != PLCType.BOOL:
                self._error(f"{expression.operator} requires BOOL operands", expression.span)
            return IRBinary(expression.operator, left, right, PLCType.BOOL)
        if isinstance(expression, AstCompare):
            left = self._expression(expression.left)
            right = self._expression(expression.right)
            numeric = {PLCType.INT, PLCType.REAL}
            if expression.operator in ("<", "<=", ">", ">="):
                if left.plc_type not in numeric or right.plc_type not in numeric:
                    self._error(f"{expression.operator} requires numeric operands", expression.span)
            elif left.plc_type != right.plc_type and not (
                left.plc_type in numeric and right.plc_type in numeric
            ):
                self._error("comparison operands have incompatible types", expression.span)
            return IRCompare(expression.operator, left, right)
        if isinstance(expression, AstEdgeCall):
            operand = self._expression(expression.operand)
            if operand.plc_type != PLCType.BOOL:
                self._error(f"{expression.kind.value} requires BOOL operand", expression.span)
            slot = f"edge_{self.edge_index}_{expression.span.line}_{expression.span.column}"
            self.edge_index += 1
            return IREdge(expression.kind, operand, slot)
        raise AssertionError(f"Unhandled expression: {expression!r}")

    @staticmethod
    def _require_writable(declaration: IRDeclaration, span: SourceSpan) -> None:
        if declaration.area == VariableArea.INPUT:
            raise PLCCompileError(
                f"input variable {declaration.name} is read-only", span.line, span.column
            )

    @staticmethod
    def _error(message: str, span: SourceSpan) -> None:
        raise PLCCompileError(message, span.line, span.column)


def compile_st(source: str) -> IRProgram:
    try:
        ast = parse_st(source)
    except PLCParseError as exc:
        raise PLCCompileError(str(exc).split(": ", 1)[-1], exc.line, exc.column) from exc
    return _Compiler(ast).compile()

