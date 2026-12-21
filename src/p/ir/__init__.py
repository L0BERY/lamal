"""Acyclic SSA for one scalar function, with explicit failure exits."""
from dataclasses import dataclass, field

from ..source import Span


@dataclass(frozen=True)
class Value:
    id: int
    kind: str

    def __str__(self):
        return f"%{self.id}"


@dataclass(frozen=True)
class Instruction:
    op: str
    args: tuple[Value, ...]
    result: Value | None
    span: Span
    failures: tuple[str, ...] = ()
    literal: int | bool | None = None
    callee: str | None = None


@dataclass(frozen=True)
class Jump:
    target: int
    args: tuple[Value, ...]


@dataclass(frozen=True)
class Branch:
    condition: Value
    yes: int
    no: int


@dataclass(frozen=True)
class Return:
    value: Value


@dataclass
class Block:
    params: tuple[Value, ...] = ()
    instructions: list[Instruction] = field(default_factory=list)
    end: Jump | Branch | Return | None = None


@dataclass
class Function:
    name: str
    inputs: tuple[str, ...]
    output: str
    blocks: list[Block]

    @property
    def signature(self):
        return self.inputs, self.output


EXITS = {
    "call": ("E_CALL_DEPTH",),
    "+": ("E_OVERFLOW",), "-": ("E_OVERFLOW",), "*": ("E_OVERFLOW",),
    "div": ("E_DIV_ZERO", "E_OVERFLOW"), "mod": ("E_DIV_ZERO",),
    "in": ("E_IN",), "assert": ("E_ASSERT",), "out": ("E_OUT",),
}


def dump(fn: Function):
    lines = [f"fn {fn.name} -> {fn.output}"]
    for i, block in enumerate(fn.blocks):
        params = ", ".join(f"{p}:{p.kind}" for p in block.params)
        lines.append(f"b{i}({params}):")
        for ins in block.instructions:
            prefix = f"{ins.result}:{ins.result.kind} = " if ins.result else ""
            args = " ".join(map(str, ins.args)) if ins.op != "const" else str(ins.literal).lower()
            if ins.op == "call":
                args = f"{ins.callee} {args}".rstrip()
            exits = " on_error " + "|".join(ins.failures) if ins.failures else ""
            lines.append(f"  {prefix}{ins.op} {args}{exits} @{ins.span.start}:{ins.span.end}")
        match block.end:
            case Branch(cond, a, b): lines.append(f"  branch {cond} b{a} b{b}")
            case Jump(target, args): lines.append(f"  jump b{target}({', '.join(map(str, args))})")
            case Return(value): lines.append(f"  return {value}")
            case _: raise ValueError("missing terminator")
    return "\n".join(lines) + "\n"
