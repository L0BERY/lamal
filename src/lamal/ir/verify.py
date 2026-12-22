"""Validate typed operations and SSA dominance before crossing the backend boundary."""
from . import Branch, EXITS, Function, Jump, Return, Value
from .. import floating
from ..ops import (ARITHMETIC, EQUALITY, FLOATS, HIGHER, INTEGER_BOUNDS, NUMBERS,
                   ORDER, valid_hex, valid_string)
from ..types import tag
from .composite import compatible, valid


class InvalidIR(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise InvalidIR(message)


def verify_instruction(ins, signatures):
    op = ins.op
    args = tuple(x.kind for x in ins.args)
    target = ins.result.kind if ins.result else None
    require(ins.failures == EXITS.get(op, ()), f"incorrect failure exits for {op}")
    if op not in ("const", "payload", "project"):
        require(ins.literal is None, "unexpected immediate")
    if op not in HIGHER | {"call"}:
        require(ins.callee is None, "unexpected call target")
    else:
        require(ins.callee in signatures, "unknown call target")
    if op == "call":
        require(signatures[ins.callee] == (args, target), "call signature mismatch")
    elif op == "const":
        literal = ins.literal
        allowed = ((type(literal) is int and target in INTEGER_BOUNDS and
                    INTEGER_BOUNDS[target][0] <= literal <= INTEGER_BOUNDS[target][1])
                   or (type(literal) is bool and target == "bool")
                   or (target in FLOATS and floating.valid(target, literal))
                   or (target == "bytes" and valid_hex(literal))
                   or (target == "str" and valid_string(literal))
                   or (tag(target) == "enum" and valid(target) and literal in target.fields)
                   or (tag(target) == "range" and type(literal) is int and valid(target)
                       and target.numbers[0] <= literal <= target.numbers[1]))
        require(not args and allowed, "invalid constant")
    elif op in {"in", "assert", "out"}:
        require(args == ("bool",) and target is None, "invalid check")
    elif op in ARITHMETIC | ORDER:
        require(len(args) == 2 and args[0] == args[1] and args[0] in NUMBERS
                and (op != "mod" or args[0] in INTEGER_BOUNDS)
                and target == (args[0] if op in ARITHMETIC else "bool"),
                "invalid numeric operation")
    elif op in EQUALITY:
        require(len(args) == 2 and args[0] == args[1] and target == "bool", "invalid equality")
    elif op == "not":
        require(args == ("bool",) and target == "bool", "invalid negation")
    else:
        require(compatible(ins, args, target, signatures), f"invalid instruction {op}")


def verify(fn: Function, signatures=None):
    if signatures is None:
        signatures = {fn.name: fn.signature}
    require(signatures.get(fn.name) == fn.signature, "inconsistent function signature")
    require(fn.blocks and valid(fn.output), "invalid function signature")
    require(tuple(p.kind for p in fn.blocks[0].params) == fn.inputs, "invalid parameters")
    definitions = {}
    guards, predicates = {}, {}
    # Blocks are topologically ordered. The immediate dominator of a join
    # is the nearest common ancestor of its predecessors in the dominator tree.
    parents = {0: 0}
    depth = {0: 0}

    def common(a, b):
        while a != b:
            if depth[a] >= depth[b]:
                a = parents[a]
            else:
                b = parents[b]
        return a

    def define(value: Value):
        require(value.id >= 0 and value.id not in definitions, "duplicate or invalid SSA id")
        require(valid(value.kind), "invalid type")
        definitions[value.id] = (index, value.kind)

    def use(value: Value):
        require(value.id in definitions, "use before definition")
        owner, kind = definitions[value.id]
        require(kind == value.kind and common(owner, index) == owner, "non-dominating or mistyped use")

    def edge(target, args, guard=None):
        require(index < target < len(fn.blocks), "invalid or backward edge")
        require(tuple(p.kind for p in fn.blocks[target].params) == tuple(a.kind for a in args),
                "edge argument mismatch")
        parents[target] = common(parents.get(target, index), index)
        guards[target] = guard if target not in guards or guards[target] == guard else None

    for index, block in enumerate(fn.blocks):
        require(index in parents, "unreachable block")
        if index:
            depth[index] = depth[parents[index]] + 1
        for param in block.params:
            define(param)
        for ins in block.instructions:
            for arg in ins.args:
                use(arg)
            verify_instruction(ins, signatures)
            if ins.op == "is_left":
                predicates[ins.result.id] = ins.args[0]
            if ins.op == "payload":
                require(guards.get(index) == (ins.args[0], ins.literal), "unguarded variant access")
            if ins.result is not None:
                define(ins.result)
        match block.end:
            case Return(value):
                use(value)
                require(value.kind == fn.output, "return type mismatch")
            case Branch(cond, yes, no):
                use(cond)
                require(cond.kind == "bool", "invalid branch condition")
                edge(yes, (), (predicates.get(cond.id), 0))
                edge(no, (), (predicates.get(cond.id), 1))
            case Jump(target, args):
                for arg in args:
                    use(arg)
                edge(target, args)
            case _:
                raise InvalidIR("missing terminator")
