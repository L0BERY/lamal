"""Forward propagation, block-local reuse and backwards liveness on verified SSA."""
from dataclasses import replace
import operator

from . import Block, Branch, Instruction, Jump, Return, Value
from .verify import verify
from ..ops import FLOATS, INTEGER_BOUNDS

PURE = {"+": operator.add, "-": operator.sub, "*": operator.mul, "min": min, "max": max,
        "==": operator.eq, "!=": operator.ne, "<": operator.lt, "<=": operator.le,
        ">": operator.gt, ">=": operator.ge, "not": operator.not_, "wide": int, "cast": int}


def fold(ins, constants):
    if ins.op == "const" or not all(a.id in constants for a in ins.args):
        return ins
    # Keep floating-point rounding and failure checks at the original node.
    if ins.result and (ins.result.kind in FLOATS or any(a.kind in FLOATS for a in ins.args)):
        return ins
    args = [constants[a.id] for a in ins.args]
    if ins.op in PURE:
        value = PURE[ins.op](*args)
    elif ins.op in ("div", "mod"):
        x, y = args
        if not y:
            return ins
        q = abs(x) // abs(y)
        if (x < 0) != (y < 0):
            q = -q
        value = q if ins.op == "div" else x - q * y
    else:
        return ins
    if type(value) is int:
        lo, hi = INTEGER_BOUNDS[ins.result.kind]
        if not lo <= value <= hi:
            return ins
    return Instruction("const", (), ins.result, ins.span, literal=value)


def propagate(fn):
    """Only reachable predecessors contribute facts to a join."""
    constants = {}
    incoming = {0: []}
    remap = {}
    blocks = []
    for index, block in enumerate(fn.blocks):
        if index not in incoming:
            continue
        remap[index] = len(blocks)
        for param, args in zip(block.params, zip(*incoming[index])):
            if all(a.id in constants for a in args):
                values = {constants[a.id] for a in args}
                if len(values) == 1:
                    constants[param.id] = values.pop()
        instructions = []
        for original in block.instructions:
            ins = fold(original, constants)
            if ins.op == "const":
                constants[ins.result.id] = ins.literal
            instructions.append(ins)
        end = block.end
        if isinstance(end, Branch) and end.condition.id in constants:
            end = Jump(end.yes if constants[end.condition.id] else end.no, ())
        if isinstance(end, Branch):
            incoming.setdefault(end.yes, []).append(())
            incoming.setdefault(end.no, []).append(())
        elif isinstance(end, Jump):
            incoming.setdefault(end.target, []).append(end.args)
        blocks.append(Block(block.params, instructions, end))

    for block in blocks:
        end = block.end
        if isinstance(end, Branch):
            block.end = Branch(end.condition, remap[end.yes], remap[end.no])
        elif isinstance(end, Jump):
            block.end = Jump(remap[end.target], end.args)
    return replace(fn, blocks=blocks)


def rewrite_end(end, lookup):
    match end:
        case Jump(target, args): return Jump(target, tuple(map(lookup, args)))
        case Branch(condition, yes, no): return Branch(lookup(condition), yes, no)
        case Return(value): return Return(lookup(value))


def reuse(fn):
    """A repeated checked expression is safe once its first evaluation succeeded."""
    aliases = {}
    blocks = []

    def lookup(value):
        return aliases.get(value.id, value)

    for block in fn.blocks:
        seen = {}
        instructions = []
        for ins in block.instructions:
            ins = replace(ins, args=tuple(map(lookup, ins.args)))
            if ins.op in PURE or ins.op in {"const", "div", "mod", "len", "project"}:
                key = (ins.op, ins.args, ins.literal, ins.result.kind)
                if key in seen:
                    aliases[ins.result.id] = seen[key]
                    continue
                seen[key] = ins.result
            instructions.append(ins)
        blocks.append(Block(block.params, instructions, rewrite_end(block.end, lookup)))
    return replace(fn, blocks=blocks)


def eliminate_dead(fn):
    """Retain eager failures even if no live value depends on their result."""
    live = set()
    blocks = []
    for i in reversed(range(len(fn.blocks))):
        block = fn.blocks[i]
        end = block.end
        if isinstance(end, Jump):
            params = fn.blocks[end.target].params
            args = tuple(a for a, p in zip(end.args, params, strict=True) if p.id in live)
            end = Jump(end.target, args)
            live.update(a.id for a in args)
        elif isinstance(end, Branch):
            live.add(end.condition.id)
        else:
            live.add(end.value.id)
        kept = []
        for ins in reversed(block.instructions):
            if ins.result and ins.result.id not in live and not ins.failures:
                continue
            live.update(v.id for v in ins.args)
            kept.append(ins)
        params = tuple(p for p in block.params if i == 0 or p.id in live)
        blocks.append(Block(params, kept[::-1], end))
    return replace(fn, blocks=blocks[::-1])


def compact(fn):
    """Reclaim unused frame slots and give values stable source-order IDs."""
    values = {}
    blocks = []

    def define(old):
        new = Value(len(values), old.kind)
        values[old] = new
        return new

    for block in fn.blocks:
        params = tuple(map(define, block.params))
        instructions = []
        for ins in block.instructions:
            args = tuple(map(values.__getitem__, ins.args))
            result = define(ins.result) if ins.result else None
            instructions.append(replace(ins, args=args, result=result))
        blocks.append(Block(params, instructions, rewrite_end(block.end, values.__getitem__)))
    return replace(fn, blocks=blocks)


PASSES = (propagate, reuse, eliminate_dead, compact)


def optimize(functions, passes=PASSES):
    signatures = {name: fn.signature for name, fn in functions.items()}
    for fn in functions.values():
        verify(fn, signatures)
    for transform in passes:
        functions = {name: transform(fn) for name, fn in functions.items()}
        for fn in functions.values():
            verify(fn, signatures)
    return functions
