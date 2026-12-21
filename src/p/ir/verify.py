"""Validate typed operations and SSA dominance before crossing the backend boundary."""
from . import Branch, EXITS, Function, Jump, Return, Value
from ..ops import ARITHMETIC, EQUALITY, MAX_INT, MIN_INT, ORDER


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
    if op != "const":
        require(ins.literal is None, "unexpected immediate")
    if op != "call":
        require(ins.callee is None, "unexpected call target")
    if op == "call":
        require(ins.callee in signatures, "unknown call target")
        require(signatures[ins.callee] == (args, target), "call signature mismatch")
    elif op == "const":
        literal = ins.literal
        valid = ((type(literal) is int and target == "int" and MIN_INT <= literal <= MAX_INT)
                 or (type(literal) is bool and target == "bool"))
        require(not args and valid, "invalid constant")
    elif op in {"in", "assert", "out"}:
        require(args == ("bool",) and target is None, "invalid check")
    elif op in ARITHMETIC | ORDER:
        require(args == ("int", "int") and target == ("int" if op in ARITHMETIC else "bool"),
                "invalid integer operation")
    elif op in EQUALITY:
        require(len(args) == 2 and args[0] == args[1] and target == "bool", "invalid equality")
    elif op == "not":
        require(args == ("bool",) and target == "bool", "invalid negation")
    else:
        raise InvalidIR(f"unknown instruction {op}")


def verify(fn: Function, signatures=None):
    if signatures is None:
        signatures = {fn.name: fn.signature}
    require(signatures.get(fn.name) == fn.signature, "inconsistent function signature")
    require(fn.blocks and fn.output in {"bool", "int"}, "invalid function signature")
    require(tuple(p.kind for p in fn.blocks[0].params) == fn.inputs, "invalid parameters")
    definitions = {}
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
        require(value.kind in {"int", "bool"}, "invalid type")
        definitions[value.id] = (index, value.kind)

    def use(value: Value):
        require(value.id in definitions, "use before definition")
        owner, kind = definitions[value.id]
        require(kind == value.kind and common(owner, index) == owner, "non-dominating or mistyped use")

    def edge(target, args):
        require(index < target < len(fn.blocks), "invalid or backward edge")
        require(tuple(p.kind for p in fn.blocks[target].params) == tuple(a.kind for a in args),
                "edge argument mismatch")
        parents[target] = common(parents.get(target, index), index)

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
            if ins.result is not None:
                define(ins.result)
        match block.end:
            case Return(value):
                use(value)
                require(value.kind == fn.output, "return type mismatch")
            case Branch(cond, yes, no):
                use(cond)
                require(cond.kind == "bool", "invalid branch condition")
                edge(yes, ())
                edge(no, ())
            case Jump(target, args):
                for arg in args:
                    use(arg)
                edge(target, args)
            case _:
                raise InvalidIR("missing terminator")
