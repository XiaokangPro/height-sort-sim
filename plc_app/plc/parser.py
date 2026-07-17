"""Lark grammar and source-position-preserving AST construction."""

from __future__ import annotations

from typing import cast

from lark import Lark, Token, Tree
from lark.exceptions import UnexpectedInput

from .model import (
    AstAssignment,
    AstBinary,
    AstBranch,
    AstCompare,
    AstDeclaration,
    AstEdgeCall,
    AstExpression,
    AstIf,
    AstLiteral,
    AstReset,
    AstSet,
    AstStatement,
    AstUnary,
    AstVariable,
    EdgeKind,
    PLCType,
    ProgramAst,
    SourceSpan,
    VariableArea,
)

GRAMMAR = r"""
?start: program
program: "PROGRAM"i NAME var_section* statement* "END_PROGRAM"i
var_section: var_kind declaration* "END_VAR"i
?var_kind: "VAR_INPUT"i -> input_kind
         | "VAR_OUTPUT"i -> output_kind
         | "VAR"i -> internal_kind
declaration: NAME ":" type_spec ";"
?type_spec: "BOOL"i -> bool_type
          | "INT"i -> int_type
          | "REAL"i -> real_type

?statement: assignment | set_stmt | reset_stmt | if_stmt
assignment: NAME ":=" expr ";"
set_stmt: "SET"i NAME ";"
reset_stmt: "RESET"i NAME ";"
if_stmt: "IF"i expr "THEN"i statement* elsif_clause* else_clause? "END_IF"i ";"
elsif_clause: "ELSIF"i expr "THEN"i statement*
else_clause: "ELSE"i statement*

?expr: or_expr
?or_expr: and_expr | or_expr OR and_expr -> binary_or
?and_expr: comparison | and_expr AND comparison -> binary_and
?comparison: unary_expr | unary_expr COMP_OP unary_expr -> compare_expr
?unary_expr: NOT unary_expr -> not_expr | atom
?atom: "TRUE"i -> true_literal
     | "FALSE"i -> false_literal
     | SIGNED_NUMBER -> number_literal
     | edge_call
     | NAME -> variable
     | "(" expr ")"
edge_call: EDGE_KIND "(" expr ")"

OR.2: "OR"i
AND.2: "AND"i
NOT.2: "NOT"i
EDGE_KIND.2: "R_TRIG"i | "F_TRIG"i
COMP_OP: "<=" | ">=" | "<>" | "=" | "<" | ">"
NAME: /[A-Za-z_][A-Za-z0-9_]*/
%import common.SIGNED_NUMBER
%import common.WS
%ignore WS
%ignore /\/\/[^\n]*/
%ignore /\(\*(?s:.*?)\*\)/
"""


class PLCParseError(ValueError):
    def __init__(self, message: str, line: int, column: int) -> None:
        super().__init__(message)
        self.line = line
        self.column = column

    def __str__(self) -> str:
        return f"line {self.line}, column {self.column}: {super().__str__()}"


_PARSER = Lark(GRAMMAR, parser="lalr", propagate_positions=True, maybe_placeholders=False)


def _span(tree: Tree[Token]) -> SourceSpan:
    return SourceSpan(
        line=int(tree.meta.line),
        column=int(tree.meta.column),
        end_line=int(tree.meta.end_line),
        end_column=int(tree.meta.end_column),
    )


def parse_st(source: str) -> ProgramAst:
    try:
        parsed = _PARSER.parse(source)
    except UnexpectedInput as exc:
        expected = ", ".join(sorted(exc.expected)) if hasattr(exc, "expected") else "valid token"
        raise PLCParseError(f"unexpected input; expected {expected}", exc.line, exc.column) from exc
    if not isinstance(parsed, Tree) or parsed.data != "program":
        raise PLCParseError("expected PROGRAM block", 1, 1)
    return _program(parsed)


def _program(tree: Tree[Token]) -> ProgramAst:
    name_token = cast(Token, tree.children[0])
    declarations: list[AstDeclaration] = []
    statements: list[AstStatement] = []
    for child in tree.children[1:]:
        if isinstance(child, Tree) and child.data == "var_section":
            declarations.extend(_var_section(child))
        elif isinstance(child, Tree):
            statements.append(_statement(child))
    return ProgramAst(str(name_token), tuple(declarations), tuple(statements), _span(tree))


def _var_section(tree: Tree[Token]) -> list[AstDeclaration]:
    kind_tree = cast(Tree[Token], tree.children[0])
    area = {
        "input_kind": VariableArea.INPUT,
        "output_kind": VariableArea.OUTPUT,
        "internal_kind": VariableArea.INTERNAL,
    }[str(kind_tree.data)]
    result: list[AstDeclaration] = []
    for child in tree.children[1:]:
        declaration = cast(Tree[Token], child)
        name = str(cast(Token, declaration.children[0]))
        type_tree = cast(Tree[Token], declaration.children[1])
        plc_type = {
            "bool_type": PLCType.BOOL,
            "int_type": PLCType.INT,
            "real_type": PLCType.REAL,
        }[str(type_tree.data)]
        result.append(AstDeclaration(name, plc_type, area, _span(declaration)))
    return result


def _statement(tree: Tree[Token]) -> AstStatement:
    if tree.data == "assignment":
        return AstAssignment(
            str(cast(Token, tree.children[0])),
            _expression(cast(Tree[Token], tree.children[1])),
            _span(tree),
        )
    if tree.data == "set_stmt":
        return AstSet(str(cast(Token, tree.children[0])), _span(tree))
    if tree.data == "reset_stmt":
        return AstReset(str(cast(Token, tree.children[0])), _span(tree))
    if tree.data == "if_stmt":
        return _if_statement(tree)
    raise PLCParseError(f"unsupported statement {tree.data}", tree.meta.line, tree.meta.column)


def _if_statement(tree: Tree[Token]) -> AstIf:
    condition = _expression(cast(Tree[Token], tree.children[0]))
    first_body: list[AstStatement] = []
    branches: list[AstBranch] = []
    else_body: tuple[AstStatement, ...] = ()
    for child in tree.children[1:]:
        node = cast(Tree[Token], child)
        if node.data == "elsif_clause":
            branch_condition = _expression(cast(Tree[Token], node.children[0]))
            branch_body = tuple(_statement(cast(Tree[Token], item)) for item in node.children[1:])
            branches.append(AstBranch(branch_condition, branch_body, _span(node)))
        elif node.data == "else_clause":
            else_body = tuple(_statement(cast(Tree[Token], item)) for item in node.children)
        else:
            first_body.append(_statement(node))
    all_branches = [AstBranch(condition, tuple(first_body), _span(tree)), *branches]
    return AstIf(tuple(all_branches), else_body, _span(tree))


def _expression(tree: Tree[Token]) -> AstExpression:
    span = _span(tree)
    if tree.data == "true_literal":
        return AstLiteral(True, PLCType.BOOL, span)
    if tree.data == "false_literal":
        return AstLiteral(False, PLCType.BOOL, span)
    if tree.data == "number_literal":
        text = str(cast(Token, tree.children[0]))
        if any(marker in text.lower() for marker in (".", "e")):
            return AstLiteral(float(text), PLCType.REAL, span)
        return AstLiteral(int(text), PLCType.INT, span)
    if tree.data == "variable":
        return AstVariable(str(cast(Token, tree.children[0])), span)
    if tree.data == "not_expr":
        return AstUnary("NOT", _expression(cast(Tree[Token], tree.children[-1])), span)
    if tree.data in ("binary_and", "binary_or"):
        return AstBinary(
            "AND" if tree.data == "binary_and" else "OR",
            _expression(cast(Tree[Token], tree.children[0])),
            _expression(cast(Tree[Token], tree.children[-1])),
            span,
        )
    if tree.data == "compare_expr":
        return AstCompare(
            str(cast(Token, tree.children[1])),
            _expression(cast(Tree[Token], tree.children[0])),
            _expression(cast(Tree[Token], tree.children[2])),
            span,
        )
    if tree.data == "edge_call":
        kind_text = str(cast(Token, tree.children[0])).upper()
        return AstEdgeCall(
            EdgeKind.RISING if kind_text == "R_TRIG" else EdgeKind.FALLING,
            _expression(cast(Tree[Token], tree.children[1])),
            span,
        )
    raise PLCParseError(f"unsupported expression {tree.data}", tree.meta.line, tree.meta.column)

