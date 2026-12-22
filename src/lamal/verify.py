"""Contract checking for the nonrecursive int/bool profile. Only verify needs Z3."""
from dataclasses import dataclass
from time import monotonic

from .diagnostics import Diagnostic
from .ops import MAX_INT, MIN_INT
from .reference import execute
from .types import CALL_LIMIT

try:
    import z3
except (ImportError, OSError):
    z3 = None


class Unproved(Exception):
    """The program or analysis exceeded the current proof profile."""


@dataclass(frozen=True)
class Result:
    status: str
    diagnostic: Diagnostic | None = None

    def summary(self, name):
        data = {"v": 1, "fn": name, "status": self.status}
        if self.diagnostic:
            for field in ("args", "reason"):
                if field in self.diagnostic.info:
                    data[field] = self.diagnostic.info[field]
        return data


def bounded(value):
    return z3.And(value >= MIN_INT, value <= MAX_INT)


class Proof:
    def __init__(self, root, functions, timeout_ms, node_limit):
        self.root = root
        self.functions = functions
        self.deadline = monotonic() + timeout_ms / 1000
        self.remaining = node_limit
        self.failures = []
        self.domain = z3.BoolVal(True)
        self.args = []
        self.bounds = []
        for param in root.params:
            name = f"arg{param.uid}"
            if param.kind == "int":
                value = z3.Int(name)
                self.bounds.append(bounded(value))
            elif param.kind == "bool":
                value = z3.Bool(name)
            else:
                raise Unproved(f"unsupported parameter type: {param.kind}")
            self.args.append(value)

    def fail_if(self, condition, path, code, span, name):
        # The union covers all unsafe inputs. For any one input, the first
        # active violation in evaluation order determines the runtime error.
        self.failures.append((z3.And(path, condition), code, span, name))

    def expression(self, expr, env, path, name):
        self.remaining -= 1
        if self.remaining < 0:
            raise Unproved("symbolic expression limit")
        if monotonic() >= self.deadline:
            raise Unproved("timeout")
        if expr.kind not in ("int", "bool"):
            raise Unproved(f"unsupported type: {expr.kind}")
        op = expr.op
        if op == "const":
            return z3.BoolVal(expr.value) if expr.kind == "bool" else z3.IntVal(expr.value)
        if op == "ref":
            return env[expr.value.uid]
        if op == "call":
            args = []
            for child in expr.args:
                args.append((yield from self.expression(child, env, path, name)))
            return (yield expr, args, path)
        if op not in {"+", "-", "*", "div", "mod", "min", "max", "==", "!=", "<",
                      ">", "<=", ">=", "not", "if", "and", "or"}:
            raise Unproved(f"unsupported operator: {op}")
        x = yield from self.expression(expr.args[0], env, path, name)
        if op == "not":
            return z3.Not(x)
        if op in ("if", "and", "or"):
            when = z3.Not(x) if op == "or" else x
            y = yield from self.expression(expr.args[1], env, z3.And(path, when), name)
            if op == "and":
                return z3.And(x, y)
            if op == "or":
                return z3.Or(x, y)
            other = yield from self.expression(expr.args[2], env, z3.And(path, z3.Not(x)), name)
            return z3.If(x, y, other)

        y = yield from self.expression(expr.args[1], env, path, name)
        match op:
            case "==": return x == y
            case "!=": return x != y
            case "<": return x < y
            case "<=": return x <= y
            case ">": return x > y
            case ">=": return x >= y
            case "min": return z3.If(x < y, x, y)
            case "max": return z3.If(x > y, x, y)
            case "+": result = x + y
            case "-": result = x - y
            case "*": result = x * y
            case "div" | "mod":
                self.fail_if(y == 0, path, "E_DIV_ZERO", expr.span, name)
                magnitude = z3.Abs(x) / z3.Abs(y)
                quotient = z3.If((x < 0) != (y < 0), -magnitude, magnitude)
                if op == "mod":
                    # The intermediate quotient may exceed int32.
                    return x - quotient * y
                result = quotient
        self.fail_if(z3.Not(bounded(result)), path, "E_OVERFLOW", expr.span, name)
        return result

    def frame(self, fn, args, path, *, entry=False):
        env = {s.uid: v for s, v in zip(fn.params, args, strict=True)}
        for step in fn.steps:
            value = yield from self.expression(step.expr, env, path, fn.qualified)
            if step.target:
                env[step.target.uid] = value
            elif entry and step.op == "in":
                # Faults in the precondition itself are checked for every input.
                self.domain = path = value
            else:
                self.fail_if(z3.Not(value), path, "E_" + step.op.upper(), step.span, fn.qualified)
        return env[fn.result.uid]

    def translate(self):
        stack = [(self.root, self.frame(self.root, self.args, self.domain, entry=True))]
        active = {self.root.qualified}
        value = None
        while stack:
            fn, frame = stack[-1]
            try:
                call, args, path = frame.send(value)
            except StopIteration as done:
                stack.pop()
                active.remove(fn.qualified)
                value = done.value
                continue
            if call.value in active:
                raise Unproved(f"recursive call: {call.value}")
            if len(stack) == CALL_LIMIT:
                self.fail_if(True, path, "E_CALL_DEPTH", call.span, fn.qualified)
                value = z3.BoolVal(False) if call.kind == "bool" else z3.IntVal(0)
                continue
            callee = self.functions[call.value]
            active.add(call.value)
            stack.append((callee, self.frame(callee, args, path)))
            value = None

    def model(self, condition):
        solver = z3.Solver()
        solver.add(*self.bounds, condition)
        ms = int((self.deadline - monotonic()) * 1000)
        if ms <= 0:
            raise Unproved("timeout")
        solver.set(timeout=ms)
        answer = solver.check()
        if answer == z3.unknown:
            raise Unproved(solver.reason_unknown())
        return solver.model() if answer == z3.sat else None

    def replay(self, model):
        values = [model.eval(a, model_completion=True) for a in self.args]
        args = [z3.is_true(v) if z3.is_bool(v) else v.as_long() for v in values]
        violation = next(((code, span, name) for cond, code, span, name in self.failures
                          if z3.is_true(model.eval(cond, model_completion=True))), None)
        try:
            execute(self.root, args, self.functions)
        except Diagnostic as exc:
            owner = exc.info.get("fn", self.root.qualified)
            if (exc.code, exc.span, owner) == violation:
                return Result("counterexample", Diagnostic(
                    "E_COUNTEREXAMPLE", exc.span, fn=self.root.qualified, args=args,
                    reason=exc.code, got={"fn": owner, "code": exc.code}))
        raise Unproved("counterexample replay mismatch")

    def check(self):
        self.translate()
        if self.failures:
            failure = self.model(z3.Or(*(item[0] for item in self.failures)))
            if failure is not None:
                return self.replay(failure)
        if not z3.is_true(self.domain) and self.model(self.domain) is None:
            return Result("vacuous", Diagnostic("E_VACUOUS", self.root.steps[0].span,
                                                fn=self.root.qualified))
        return Result("proved")


def verify_function(fn, functions, *, timeout_ms=3000, node_limit=20000):
    reason = "Z3 unavailable. Install z3-solver from tools/verify-requirements.txt"
    if z3 is not None:
        try:
            return Proof(fn, functions, timeout_ms, node_limit).check()
        except (Unproved, z3.Z3Exception, RecursionError) as exc:
            reason = str(exc)
    return Result("unknown", Diagnostic("E_UNPROVED", fn.span, fn=fn.qualified, reason=reason))
