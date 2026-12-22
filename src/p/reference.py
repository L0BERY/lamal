"""Independent tree interpreter for differential testing, never used for codegen."""
from .diagnostics import Diagnostic
from .ops import MIN_INT, MAX_INT, HIGHER, valid_string
from .types import CALL_LIMIT, Expr, Program, tag
from .check import construct


def validate(value, kind, path):
    """Validate a decoded JSON argument and canonicalize record field order."""
    op = tag(kind)
    if op in ("int", "range"):
        lo, hi = (MIN_INT, MAX_INT) if op == "int" else kind.numbers
        if type(value) is int and lo <= value <= hi:
            return value
    elif op == "bool" and type(value) is bool:
        return value
    elif op == "str" and valid_string(value):
        return value
    elif op in ("vec", "array", "pair") and isinstance(value, list):
        length = {"vec": len(value), "pair": 2}.get(op)
        if length is None:
            length = kind.numbers[0]
        if len(value) == length <= MAX_INT:
            return [validate(v, kind.items[i if op == "pair" else 0], f"{path}/{i}")
                    for i, v in enumerate(value)]
    elif op == "record" and isinstance(value, dict) and value.keys() == set(kind.fields):
        return {key: validate(value[key], t, f"{path}/{key}")
                for key, t in zip(kind.fields, kind.items)}
    elif op in ("opt", "res") and isinstance(value, dict) and len(value) == 1:
        key, payload = next(iter(value.items()))
        if op == "opt" and key == "none" and payload is True:
            return value
        keys = ("some",) if op == "opt" else ("ok", "err")
        if key in keys:
            return {key: validate(payload, kind.items[keys.index(key)], f"{path}/{key}")}
    raise Diagnostic("E_INPUT", path=path)


def _iterate(expr, args):
    op = expr.op
    if op == "repeat":
        n, acc = args
        if n < 0:
            raise Diagnostic("E_COUNT", expr.span)
        for _ in range(n):
            acc = yield expr, [acc]
        return acc
    acc = args[0] if op == "fold" else []
    for item in args[-1]:
        partial = yield expr, [acc, item] if op == "fold" else [item]
        if op == "fold":
            acc = partial
        elif op == "map":
            acc.append(partial)
        elif op == "filter" and partial:
            acc.append(item)
        elif op == "find" and partial:
            return {"some": item}
    return {"none": True} if op == "find" else acc


def _eval(expr: Expr, env):
    op = expr.op
    if op == "const":
        return expr.value
    if op == "ref":
        return env[expr.value.uid]
    if op in HIGHER | {"call", "pair", "record", "none", "some", "ok", "err", "array", "vec"}:
        args = []
        for child in expr.args:
            args.append((yield from _eval(child, env)))
        if op == "call":
            return (yield expr, args)
        if op in HIGHER:
            return (yield from _iterate(expr, args))
        return construct(op, expr.kind, args)
    x = yield from _eval(expr.args[0], env)
    if op == "match":
        key, payload = next(iter(x.items()))
        side = int(key in ("none", "err"))
        if key != "none":
            env[expr.value[side].uid] = payload
        return (yield from _eval(expr.args[1 + side], env))
    if op == "project":
        source = expr.args[0].kind
        return x[source.fields[expr.value] if source.tag == "record" else expr.value]
    if op == "fit":
        lo, hi = expr.kind.items[0].numbers
        return {"some": x} if lo <= x <= hi else {"none": True}
    if op == "fix":
        return {"some": x} if len(x) == expr.kind.items[0].numbers[0] else {"none": True}
    if op in ("wide", "to_vec"):
        return x
    if op == "sort":
        return sorted(x)
    if op == "len":
        return len(x)
    if op == "sum":
        acc = 0
        for item in x:
            acc += item
            if not MIN_INT <= acc <= MAX_INT:
                raise Diagnostic("E_OVERFLOW", expr.span)
        return acc
    if op == "if":
        return (yield from _eval(expr.args[1 if x else 2], env))
    if op == "and":
        return x and (yield from _eval(expr.args[1], env))
    if op == "or":
        return x or (yield from _eval(expr.args[1], env))
    if op == "not":
        return not x
    y = yield from _eval(expr.args[1], env)
    match op:
        case "at": return {"some": x[y]} if 0 <= y < len(x) else {"none": True}
        case "push" | "concat":
            suffix = [y] if op == "push" else y
            if len(x) + len(suffix) > MAX_INT:
                raise Diagnostic("E_SIZE", expr.span)
            return x + suffix
        case "zip": return [[a, b] for a, b in zip(x, y)]
        case "+": value = x + y
        case "-": value = x - y
        case "*": value = x * y
        case "div" | "mod":
            if y == 0:
                raise Diagnostic("E_DIV_ZERO", expr.span)
            q = abs(x) // abs(y)
            if (x < 0) != (y < 0):
                q = -q
            value = q if op == "div" else x - q * y
        case "min": return min(x, y)
        case "max": return max(x, y)
        case "==": return x == y
        case "!=": return x != y
        case "<": return x < y
        case "<=": return x <= y
        case ">": return x > y
        case ">=": return x >= y
        case _: raise ValueError(f"unhandled operator {op}")
    if not MIN_INT <= value <= MAX_INT:
        raise Diagnostic("E_OVERFLOW", expr.span)
    return value


def _frame(program: Program, args):
    env = {s.uid: v for s, v in zip(program.params, args, strict=True)}
    for step in program.steps:
        value = yield from _eval(step.expr, env)
        if step.target:
            env[step.target.uid] = value
        elif not value:
            raise Diagnostic("E_" + step.op.upper(), step.span)
    return env[program.result.uid]


def execute(program: Program, args, functions=None):
    """Only expression subtrees use yield from. User calls suspend their caller."""
    functions = functions or {program.qualified: program}
    if len(args) != len(program.params):
        raise Diagnostic("E_INPUT")
    # External values enter once. Internal calls share immutable typed values.
    inputs = [validate(v, s.kind, f"/{i}") for i, (s, v) in enumerate(zip(program.params, args))]
    stack = [(program, _frame(program, inputs))]
    result = None
    while stack:
        current, frame = stack[-1]
        try:
            call, inputs = frame.send(result)
            if len(stack) == CALL_LIMIT:
                raise Diagnostic("E_CALL_DEPTH", call.span)
            callee = functions[call.value]
            stack.append((callee, _frame(callee, inputs)))
            result = None
        except StopIteration as done:
            stack.pop()
            result = done.value
        except Diagnostic as exc:
            if len(stack) > 1:
                exc.info["fn"] = current.qualified
            raise
    return result
