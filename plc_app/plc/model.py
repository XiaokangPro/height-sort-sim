"""AST and the single executable PLC intermediate representation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TypeAlias


class PLCType(str, Enum):
    BOOL = "BOOL"
    INT = "INT"
    REAL = "REAL"


class VariableArea(str, Enum):
    INPUT = "INPUT"
    OUTPUT = "OUTPUT"
    INTERNAL = "INTERNAL"


class EdgeKind(str, Enum):
    RISING = "R_TRIG"
    FALLING = "F_TRIG"


@dataclass(frozen=True, slots=True)
class SourceSpan:
    line: int
    column: int
    end_line: int
    end_column: int


@dataclass(frozen=True, slots=True)
class AstDeclaration:
    name: str
    plc_type: PLCType
    area: VariableArea
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class AstLiteral:
    value: bool | int | float
    plc_type: PLCType
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class AstVariable:
    name: str
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class AstUnary:
    operator: str
    operand: AstExpression
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class AstBinary:
    operator: str
    left: AstExpression
    right: AstExpression
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class AstCompare:
    operator: str
    left: AstExpression
    right: AstExpression
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class AstEdgeCall:
    kind: EdgeKind
    operand: AstExpression
    span: SourceSpan


AstExpression: TypeAlias = (
    AstLiteral | AstVariable | AstUnary | AstBinary | AstCompare | AstEdgeCall
)


@dataclass(frozen=True, slots=True)
class AstAssignment:
    target: str
    expression: AstExpression
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class AstSet:
    target: str
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class AstReset:
    target: str
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class AstBranch:
    condition: AstExpression
    statements: tuple[AstStatement, ...]
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class AstIf:
    branches: tuple[AstBranch, ...]
    else_statements: tuple[AstStatement, ...]
    span: SourceSpan


AstStatement: TypeAlias = AstAssignment | AstSet | AstReset | AstIf


@dataclass(frozen=True, slots=True)
class ProgramAst:
    name: str
    declarations: tuple[AstDeclaration, ...]
    statements: tuple[AstStatement, ...]
    span: SourceSpan


@dataclass(frozen=True, slots=True)
class IRDeclaration:
    name: str
    plc_type: PLCType
    area: VariableArea
    hidden: bool = False

    @property
    def key(self) -> str:
        return self.name.casefold()


@dataclass(frozen=True, slots=True)
class IRLiteral:
    value: bool | int | float
    plc_type: PLCType


@dataclass(frozen=True, slots=True)
class IRVariable:
    name: str
    plc_type: PLCType


@dataclass(frozen=True, slots=True)
class IRUnary:
    operator: str
    operand: IRExpression
    plc_type: PLCType


@dataclass(frozen=True, slots=True)
class IRBinary:
    operator: str
    left: IRExpression
    right: IRExpression
    plc_type: PLCType


@dataclass(frozen=True, slots=True)
class IRCompare:
    operator: str
    left: IRExpression
    right: IRExpression
    plc_type: PLCType = PLCType.BOOL


@dataclass(frozen=True, slots=True)
class IREdge:
    kind: EdgeKind
    operand: IRExpression
    slot_id: str
    plc_type: PLCType = PLCType.BOOL


IRExpression: TypeAlias = IRLiteral | IRVariable | IRUnary | IRBinary | IRCompare | IREdge


@dataclass(frozen=True, slots=True)
class IRAssignment:
    target: str
    expression: IRExpression
    source: SourceSpan | None = None


@dataclass(frozen=True, slots=True)
class IRSet:
    target: str
    source: SourceSpan | None = None


@dataclass(frozen=True, slots=True)
class IRReset:
    target: str
    source: SourceSpan | None = None


@dataclass(frozen=True, slots=True)
class IRBranch:
    condition: IRExpression
    statements: tuple[IRStatement, ...]


@dataclass(frozen=True, slots=True)
class IRIf:
    branches: tuple[IRBranch, ...]
    else_statements: tuple[IRStatement, ...]
    source: SourceSpan | None = None


IRStatement: TypeAlias = IRAssignment | IRSet | IRReset | IRIf


@dataclass(frozen=True, slots=True)
class IRProgram:
    name: str
    declarations: tuple[IRDeclaration, ...]
    statements: tuple[IRStatement, ...]

    @property
    def symbols(self) -> dict[str, IRDeclaration]:
        return {declaration.key: declaration for declaration in self.declarations}

