"""Independent tree interpreter for differential testing, never used for codegen."""
from .diagnostics import Diagnostic
from .ops import MIN_INT, MAX_INT
from .types import CALL_LIMIT, Expr, Program


def _eval(expr: Expr, env):
    op = expr.op
    if op == "const":
        return expr.value
    if op == "ref":
        return env[expr.value.uid]
    if op == "call":
        args = []
        for child in expr.args:
            args.append((yield from _eval(child, env)))
        return (yield expr, args)
    x = yield from _eval(expr.args[0], env)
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
    if len(args) != len(program.params):
        raise Diagnostic("E_INPUT")
    env = {}
    for symbol, value in zip(program.params, args):
        if symbol.kind == "int":
            valid = type(value) is int and MIN_INT <= value <= MAX_INT
        else:
            valid = type(value) is bool
        if not valid:
            raise Diagnostic("E_INPUT", path=f"/{symbol.uid}")
        env[symbol.uid] = value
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
    stack = [(program, _frame(program, args))]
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
