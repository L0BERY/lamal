"""Checked scalar trees. Symbol identity is independent of source spelling."""
from dataclasses import dataclass
from .source import Span

CALL_LIMIT = 1024


@dataclass(frozen=True)
class Signature:
    name: str
    args: tuple[tuple[str, str], ...]
    ret: str
    pre: str | None
    post: str | None

    def public(self):
        return {"name": self.name, "args": self.args, "ret": self.ret,
                "in": self.pre, "out": self.post}


@dataclass(frozen=True)
class Symbol:
    uid: int
    name: str
    kind: str


@dataclass(frozen=True)
class Expr:
    op: str
    kind: str
    span: Span
    args: tuple["Expr", ...] = ()
    value: int | bool | Symbol | str | None = None
    # Present only in the editor, for a result of unresolved type.
    variable: int | None = None


@dataclass(frozen=True)
class Step:
    op: str
    span: Span
    expr: Expr
    target: Symbol | None = None


@dataclass(frozen=True)
class Example:
    span: Span
    args: tuple[int | bool, ...]
    expected: int | bool | str  # str denotes an expected runtime failure


@dataclass(frozen=True)
class Program:
    name: str
    span: Span
    params: tuple[Symbol, ...]
    steps: tuple[Step, ...]
    result: Symbol
    tests: tuple[Example, ...]
    module: str = ""

    @property
    def qualified(self):
        return f"{self.module}.{self.name}" if self.module else self.name
