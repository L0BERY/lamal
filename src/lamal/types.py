"""Types and checked trees. Record identities include the defining module."""
from __future__ import annotations
from dataclasses import dataclass
from .source import Span

CALL_LIMIT = 1024


@dataclass(frozen=True, eq=False)
class Compound:
    tag: str
    items: tuple[Kind, ...] = ()
    numbers: tuple[int, ...] = ()
    name: str = ""
    fields: tuple[str, ...] = ()

    def __post_init__(self):
        # Cache the structural hash once per node of the type DAG. A record
        # can refer to the same nested record in several different fields.
        key = self.tag, self.items, self.numbers, self.name, self.fields
        object.__setattr__(self, "_hash", hash(key))

    def __hash__(self):
        return self._hash

    def __eq__(self, other):
        if self is other:
            return True
        if not isinstance(other, Compound) or self._hash != other._hash:
            return False
        pending, seen = [(self, other)], set()
        while pending:
            a, b = pending.pop()
            if a is b or (id(a), id(b)) in seen:
                continue
            if not isinstance(a, Compound) or not isinstance(b, Compound):
                if a != b:
                    return False
                continue
            if (a.tag != b.tag or a.name != b.name or a.numbers != b.numbers
                    or a.fields != b.fields or len(a.items) != len(b.items)):
                return False
            seen.add((id(a), id(b)))
            pending.extend(zip(a.items, b.items))
        return True

    def __str__(self):
        return spelling(self)


class Variable:
    """Fresh type variable used only during checking of incomplete expressions."""
    __slots__ = ()


Kind = str | Compound | Variable


def tag(kind):
    return kind.tag if isinstance(kind, Compound) else kind


def spelling(kind, module=""):
    if isinstance(kind, Variable):
        return "?"
    if not isinstance(kind, Compound):
        return kind
    if kind.tag in ("record", "enum"):
        return kind.name.removeprefix(module + ".") if module else kind.name
    text = " ".join([kind.tag, *map(str, kind.numbers),
                     *(spelling(t, module) for t in kind.items)])
    return f"[{text}]" if kind.tag == "tuple" else text


def entry_type(kind):
    """Element stored by a set or dictionary, also exposed by to_vec."""
    return Compound("pair", kind.items) if kind.tag == "dict" else kind.items[0]


@dataclass(frozen=True)
class Signature:
    name: str
    args: tuple[tuple[str, Kind], ...]
    ret: Kind
    pre: str | None
    post: str | None

    def public(self, module=""):
        return {"name": self.name, "args": [(n, spelling(t, module)) for n, t in self.args],
                "ret": spelling(self.ret, module),
                "in": self.pre, "out": self.post}


@dataclass(frozen=True)
class Symbol:
    uid: int
    name: str
    kind: Kind


@dataclass(frozen=True)
class Expr:
    op: str
    kind: Kind
    span: Span
    args: tuple["Expr", ...] = ()
    value: int | float | bool | Symbol | str | tuple[Symbol, ...] | None = None


@dataclass(frozen=True)
class Step:
    op: str
    span: Span
    expr: Expr
    target: Symbol | None = None


@dataclass(frozen=True)
class Example:
    span: Span
    args: tuple[object, ...]
    expected: object
    failure: bool = False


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
