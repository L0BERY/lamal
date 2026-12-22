"""Independent tree interpreter for differential testing, never used for codegen."""
from . import floating
from .diagnostics import Diagnostic
from .ops import FLOATS, INTEGER_BOUNDS, KEYED, MAX_INT, HIGHER, valid_string
from .types import CALL_LIMIT, Expr, Program, entry_type, tag
from .check import constant, construct
from .values import Keyed, equal


def validate(value, kind, path):
    """Canonicalize decoded values without recursing down record dependencies."""
    result = [None]
    pending = [(value, kind, path, result, 0)]
    while pending:
        v, t, where, parent, key = pending.pop()
        if t is None:
            # Validate uniqueness after rounding and validating each child.
            if parent.position(parent.key(v[key])) != len(parent):
                raise Diagnostic("E_INPUT", path=where)
            parent.append(v[key])
            continue
        op = tag(t)
        if op in INTEGER_BOUNDS or op == "range":
            lo, hi = t.numbers if op == "range" else INTEGER_BOUNDS[op]
            if type(v) is int and lo <= v <= hi:
                parent[key] = v
                continue
        elif op in FLOATS and type(v) in (float, int):
            try:
                parent[key] = floating.rounded(op, v)
                continue
            except (OverflowError, ValueError):
                pass
        elif (op == "bool" and type(v) is bool) or (op == "str" and valid_string(v)):
            parent[key] = v
            continue
        elif op == "enum" and isinstance(v, str) and v in t.fields:
            parent[key] = v
            continue
        elif op in KEYED and isinstance(v, list) and len(v) <= MAX_INT:
            parent[key] = result_items = Keyed(op)
            slots = [None] * len(v)
            element = entry_type(t)
            for i in reversed(range(len(v))):
                pending.append((slots, None, f"{where}/{i}", result_items, i))
                pending.append((v[i], element, f"{where}/{i}", slots, i))
            continue
        elif op in ("vec", "array", "pair", "tuple", "bytes") and isinstance(v, list):
            length = len(v)
            if op == "array":
                length = t.numbers[0]
            elif op in ("pair", "tuple"):
                length = len(t.items)
            if len(v) == length <= MAX_INT:
                parent[key] = items = [None] * length
                for i in reversed(range(length)):
                    child = "u8" if op == "bytes" else t.items[i if op in ("pair", "tuple") else 0]
                    pending.append((v[i], child, f"{where}/{i}", items, i))
                continue
        elif op == "record" and isinstance(v, dict) and v.keys() == set(t.fields):
            parent[key] = record = {}
            for i in reversed(range(len(t.fields))):
                name = t.fields[i]
                pending.append((v[name], t.items[i], f"{where}/{name}", record, name))
            continue
        elif op in ("opt", "res") and isinstance(v, dict) and len(v) == 1:
            name, payload = next(iter(v.items()))
            if op == "opt" and name == "none" and payload is True:
                parent[key] = v
                continue
            keys = ("some",) if op == "opt" else ("ok", "err")
            if name in keys:
                parent[key] = variant = {}
                pending.append((payload, t.items[keys.index(name)], f"{where}/{name}", variant, name))
                continue
        raise Diagnostic("E_INPUT", path=where)
    return result[0]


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


def _eval(expr: Expr, env, check):
    op = expr.op
    if op == "const":
        if check and expr.kind == "bytes":
            check(len(expr.value) // 2)
        return constant(expr)
    if op == "ref":
        return env[expr.value.uid]
    if op in HIGHER | KEYED | {"call", "pair", "tuple", "record", "none", "some", "ok", "err", "array", "vec"}:
        args = []
        for child in expr.args:
            args.append((yield from _eval(child, env, check)))
        if op == "call":
            return (yield expr, args)
        if op in HIGHER:
            if check and op in ("map", "filter"):
                check(len(args[-1]))
            return (yield from _iterate(expr, args))
        if check and op in ("array", "vec", "set", "dict", "tuple"):
            check(len(args))
        return construct(op, expr.kind, args, check)
    x = yield from _eval(expr.args[0], env, check)
    if op == "match":
        key, payload = next(iter(x.items()))
        side = int(key in ("none", "err"))
        if key != "none":
            env[expr.value[side].uid] = payload
        return (yield from _eval(expr.args[1 + side], env, check))
    if op == "project":
        source = expr.args[0].kind
        return x[source.fields[expr.value] if source.tag == "record" else expr.value]
    if op == "fit":
        lo, hi = expr.kind.items[0].numbers
        return {"some": x} if lo <= x <= hi else {"none": True}
    if op == "fix":
        return {"some": x} if len(x) == expr.kind.items[0].numbers[0] else {"none": True}
    if op == "to_vec" and isinstance(x, Keyed):
        if check:
            check(len(x))
        return list(x)
    if op in ("wide", "to_vec", "to_bytes"):
        return x
    if op == "cast":
        if expr.kind in FLOATS:
            try:
                return floating.rounded(expr.kind, x)
            except OverflowError:
                raise Diagnostic("E_OVERFLOW", expr.span) from None
        x = int(x)
        lo, hi = INTEGER_BOUNDS[expr.kind]
        if not lo <= x <= hi:
            raise Diagnostic("E_OVERFLOW", expr.span)
        return x
    if op == "sort":
        if check:
            check(len(x))
        return sorted(x)
    if op == "len":
        return len(x)
    if op == "sum":
        if expr.kind in FLOATS:
            acc = 0.0
            for item in x:
                acc = float_operation(expr, "+", acc, item)
            return acc
        lo, hi = INTEGER_BOUNDS[expr.kind]
        acc = 0
        for item in x:
            acc += item
            if not lo <= acc <= hi:
                raise Diagnostic("E_OVERFLOW", expr.span)
        return acc
    if op == "if":
        return (yield from _eval(expr.args[1 if x else 2], env, check))
    if op == "and":
        return x and (yield from _eval(expr.args[1], env, check))
    if op == "or":
        return x or (yield from _eval(expr.args[1], env, check))
    if op == "not":
        return not x
    y = yield from _eval(expr.args[1], env, check)
    if op in ("has", "lookup", "put", "insert", "remove"):
        i = x.position(y[0] if op == "put" else y, check)
        found = i < len(x)
        if op == "has":
            return found
        if op == "lookup":
            return {"some": x[i][1]} if found else {"none": True}
        if (op == "remove" and not found) or (op == "insert" and found):
            return x
        if not found and len(x) == MAX_INT:
            raise Diagnostic("E_SIZE", expr.span)
        if check:
            check(len(x) + (not found))
        result = Keyed(expr.kind.tag, x)
        if op == "remove":
            del result[i]
        elif found:
            result[i] = y
        else:
            result.append(y)
        return result
    if expr.kind in FLOATS and op in floating.OPERATIONS:
        return float_operation(expr, op, x, y)
    match op:
        case "at": return {"some": x[y]} if 0 <= y < len(x) else {"none": True}
        case "push" | "concat":
            suffix = [y] if op == "push" else y
            if len(x) + len(suffix) > MAX_INT:
                raise Diagnostic("E_SIZE", expr.span)
            if check:
                check(len(x) + len(suffix))
            return x + suffix
        case "zip":
            if check:
                check(min(len(x), len(y)))
            return [[a, b] for a, b in zip(x, y)]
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
        case "==": return equal(x, y, check)
        case "!=": return not equal(x, y, check)
        case "<": return x < y
        case "<=": return x <= y
        case ">": return x > y
        case ">=": return x >= y
        case _: raise ValueError(f"unhandled operator {op}")
    lo, hi = INTEGER_BOUNDS[expr.kind]
    if not lo <= value <= hi:
        raise Diagnostic("E_OVERFLOW", expr.span)
    return value


def float_operation(expr, op, x, y):
    try:
        return floating.arithmetic(expr.kind, op, x, y)
    except OverflowError:
        raise Diagnostic("E_OVERFLOW", expr.span) from None
    except ZeroDivisionError:
        raise Diagnostic("E_DIV_ZERO", expr.span) from None


def _frame(program: Program, args, check):
    env = {s.uid: v for s, v in zip(program.params, args, strict=True)}
    for step in program.steps:
        value = yield from _eval(step.expr, env, check)
        if step.target:
            env[step.target.uid] = value
        elif not value:
            raise Diagnostic("E_" + step.op.upper(), step.span)
    return env[program.result.uid]


def execute(program: Program, args, functions=None, *, check=None):
    """Only expression subtrees use yield from. User calls suspend their caller."""
    functions = functions or {program.qualified: program}
    if len(args) != len(program.params):
        raise Diagnostic("E_INPUT")
    # External values enter once. Internal calls share immutable typed values.
    inputs = [validate(v, s.kind, f"/{i}") for i, (s, v) in enumerate(zip(program.params, args))]
    stack = [(program, _frame(program, inputs, check))]
    result = None
    while stack:
        if check:
            check()
        current, frame = stack[-1]
        try:
            call, inputs = frame.send(result)
            if len(stack) == CALL_LIMIT:
                raise Diagnostic("E_CALL_DEPTH", call.span)
            callee = functions[call.value]
            stack.append((callee, _frame(callee, inputs, check)))
            result = None
        except StopIteration as done:
            stack.pop()
            result = done.value
        except Diagnostic as exc:
            if len(stack) > 1:
                exc.info["fn"] = current.qualified
            raise
    return result
