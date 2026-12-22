"""Contract checking for nonrecursive functions. Only verify needs Z3."""
from dataclasses import dataclass
from time import monotonic

from .diagnostics import Diagnostic
from .ops import FLOATS, HIGHER, INTEGER_BOUNDS, KEYED, MAX_INT
from .reference import execute
from .symbolic import (Unproved, Values, bounded, data, entry_key, field, finite, fp_literal,
                       indexed, left, payload, size, z3)
from .types import CALL_LIMIT, tag

UNROLL_LIMIT = 32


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


class Proof:
    def __init__(self, root, functions, timeout_ms, node_limit):
        self.root = root
        self.functions = functions
        self.deadline = monotonic() + timeout_ms / 1000
        self.remaining = node_limit
        self.failures = []
        self.divisor_prefix = None
        self.domain = z3.BoolVal(True)
        self.args = []
        self.bounds = []
        self.values = Values(self.visit)
        self.incomplete = []
        self.map_indices = []
        self.positions = {}
        self.term_sizes = {}
        for param in root.params:
            value = z3.Const(f"arg{param.uid}", self.values.sort(param.kind))
            self.bounds.append(self.values.valid(param.kind, value))
            self.args.append(value)

    def check_time(self):
        if monotonic() >= self.deadline:
            raise Unproved("timeout")

    def visit(self, count=1):
        self.remaining -= count
        if self.remaining < 0:
            raise Unproved("symbolic expression limit")
        self.check_time()

    def array_lambda(self, index, body):
        # Binding an index can expand shared terms. Count every occurrence
        # while traversing the underlying DAG once, before entering Z3.
        def expanded(term):
            if term not in self.term_sizes:
                cost = 1 + sum(expanded(child) for child in term.children())
                self.term_sizes[term] = cost
            return self.term_sizes[term]

        self.visit(expanded(body))
        return z3.Lambda(index, body)

    def fail_if(self, condition, path, code, span, name):
        # The union covers all unsafe inputs. For any one input, the first
        # active violation in evaluation order determines the runtime error.
        self.failures.append((z3.And(path, condition), code, span, name))

    def checked_float(self, value, path, span, name):
        self.fail_if(z3.Not(finite(value)), path, "E_OVERFLOW", span, name)
        return z3.If(z3.fpIsZero(value), z3.fpPlusZero(value.sort()), value)

    def cast(self, expr, x, path, name):
        source, target = expr.args[0].kind, expr.kind
        if target in FLOATS:
            sort = self.values.sort(target)
            if source not in FLOATS:
                signed = INTEGER_BOUNDS[source][0] < 0
                convert = z3.fpSignedToFP if signed else z3.fpUnsignedToFP
                width = (INTEGER_BOUNDS[source][1] - INTEGER_BOUNDS[source][0]).bit_length()
                # Every supported integer is within binary32's finite range.
                return convert(z3.RNE(), z3.Int2BV(x, width), sort)
            if source == target:
                return x
            value = z3.fpToFP(z3.RNE(), x, sort)
            if target == "f64":
                return value
            return self.checked_float(value, path, expr.span, name)

        lo, hi = INTEGER_BOUNDS[target]
        if source in FLOATS:
            # Round first. Both interval endpoints are exact powers of two
            # (or zero), including the exclusive bound 2^64.
            truncated = z3.fpRoundToIntegral(z3.RTZ(), x)
            invalid = z3.Or(truncated < fp_literal(source, lo),
                            truncated >= fp_literal(source, hi + 1))
            self.fail_if(invalid, path, "E_OVERFLOW", expr.span, name)
            width = (hi - lo).bit_length()
            convert = z3.fpToSBV if lo < 0 else z3.fpToUBV
            return z3.BV2Int(convert(z3.RTZ(), x, z3.BitVecSort(width)), is_signed=lo < 0)
        self.fail_if(z3.Not(bounded(x, lo, hi)), path, "E_OVERFLOW", expr.span, name)
        return x

    def position(self, kind, xs, key, upper=None):
        """Find the unique matching entry or return the logical length."""
        n = size(xs)

        def matches(i):
            return self.values.equal(kind.items[0], entry_key(kind, data(xs)[i]), key)

        if upper is None:
            length = z3.simplify(n)
            if z3.is_int_value(length):
                upper = length.as_long()
        if upper is not None and upper <= UNROLL_LIMIT:
            pos = n
            for i in reversed(range(upper)):
                pos = z3.If(z3.And(i < n, matches(i)), i, pos)
            return z3.simplify(pos)

        # A witness depends on every enclosing map index. A single free
        # position shared across callbacks could exclude valid inputs.
        indices = [i for i, _ in self.map_indices]
        # Reuse the same search for e.g. a guarded put after has. Simplify
        # the projection of a freshly constructed key/value pair first.
        search = (kind, xs, z3.simplify(key), *indices)
        if search in self.positions:
            return self.positions[search]
        if indices:
            witness = z3.FreshFunction(*(i.sort() for i in indices), z3.IntSort())
            pos = witness(*indices)
        else:
            pos = z3.FreshInt()
        absent = indexed(n, lambda i: z3.Not(matches(i)))
        rule = z3.If(pos == n, absent, z3.And(pos >= 0, pos < n, matches(pos)))
        if indices:
            active = z3.And(*(z3.And(i >= 0, i < length) for i, length in self.map_indices))
            rule = z3.ForAll(indices, z3.Implies(active, rule))
        self.bounds.append(rule)
        self.positions[search] = pos
        return pos

    def update(self, kind, xs, pos, entry):
        n = size(xs)
        if kind.tag == "set":
            # Equal elements may have different insertion orders inside.
            pos_data = z3.If(pos == n, z3.Store(data(xs), pos, entry), data(xs))
        else:
            pos_data = z3.Store(data(xs), pos, entry)
        return self.values.sort(kind).sequence(z3.If(pos == n, n + 1, n), pos_data)

    def keyed(self, expr, args, path, name):
        op = expr.op
        if op in KEYED:
            kind = expr.kind
            xs = self.values.literal(kind, [])
            for i, entry in enumerate(args):
                pos = self.position(kind, xs, entry_key(kind, entry), i)
                xs = self.update(kind, xs, pos, entry)
            return xs
        kind = expr.args[0].kind
        xs, arg = args
        key = entry_key(kind, arg) if op == "put" else arg
        pos = self.position(kind, xs, key)
        n = size(xs)
        if op == "has":
            return pos < n
        if op == "lookup":
            option = self.values.sort(expr.kind)
            return z3.If(pos < n, option.left(field(data(xs)[pos], 1)), option.constructor(1)())
        if op == "remove":
            i = z3.FreshInt()
            items = self.array_lambda(i, data(xs)[z3.If(i < pos, i, i + 1)])
            return self.values.sort(kind).sequence(z3.If(pos < n, n - 1, n), items)
        self.fail_if(pos == MAX_INT, path, "E_SIZE", expr.span, name)
        return self.update(kind, xs, pos, arg)

    def expression(self, expr, env, path, name):
        self.visit()
        op, kind = expr.op, expr.kind
        if op == "const":
            if kind == "str":
                return self.values.literal(kind, list(map(ord, expr.value)))
            if kind == "bytes":
                return self.values.literal(kind, bytes.fromhex(expr.value))
            if kind in FLOATS:
                return fp_literal(kind, expr.value)
            if tag(kind) == "enum":
                return z3.IntVal(kind.fields.index(expr.value))
            return z3.BoolVal(expr.value) if kind == "bool" else z3.IntVal(expr.value)
        if op == "ref":
            return env[expr.value.uid]
        if op in ("if", "and", "or", "match"):
            x = yield from self.expression(expr.args[0], env, path, name)
            if op == "match":
                for i, binding in enumerate(expr.value):
                    env[binding.uid] = payload(x, i)
                x = left(x)
            when = z3.Not(x) if op == "or" else x
            y = yield from self.expression(expr.args[1], env, z3.And(path, when), name)
            if op == "and":
                return z3.And(x, y)
            if op == "or":
                return z3.Or(x, y)
            other = yield from self.expression(expr.args[2], env, z3.And(path, z3.Not(x)), name)
            return z3.If(x, y, other)

        args = []
        for child in expr.args:
            args.append((yield from self.expression(child, env, path, name)))
        if op == "call":
            return (yield expr, args, path)
        if op in HIGHER or op in ("sum", "sort"):
            return (yield from self.iteration(expr, args, path, name))
        if op in ("vec", "array"):
            return self.values.literal(kind, args)
        if op in KEYED | {"has", "lookup", "put", "insert", "remove"}:
            return self.keyed(expr, args, path, name)
        if op in ("pair", "record", "tuple"):
            return self.values.sort(kind).product(*args)
        if op in ("some", "none", "ok", "err"):
            return self.values.sort(kind).constructor(int(op in ("none", "err")))(*args)

        x = args[0]
        if op == "project":
            return field(x, expr.value)
        if op in ("wide", "to_vec", "to_bytes"):
            return x
        if op == "cast":
            return self.cast(expr, x, path, name)
        if op in ("fit", "fix", "at"):
            option = self.values.sort(kind)
            if op == "fit":
                test, value = bounded(x, *kind.items[0].numbers), x
            elif op == "fix":
                test, value = size(x) == kind.items[0].numbers[0], x
            else:
                i = args[1]
                test, value = z3.And(i >= 0, i < size(x)), data(x)[i]
                if expr.args[0].kind == "str":
                    value = self.values.literal("str", [value])
            return z3.If(test, option.left(value), option.constructor(1)())
        if op == "len":
            return size(x)
        if op == "not":
            return z3.Not(x)

        y = args[1]
        if op in ("==", "!="):
            same = self.values.equal(expr.args[0].kind, x, y)
            return same if op == "==" else z3.Not(same)
        if op in ("push", "concat", "zip"):
            seq = self.values.sort(kind)
            i = z3.FreshInt()
            if op == "zip":
                n = z3.If(size(x) < size(y), size(x), size(y))
                pair = self.values.sort(kind.items[0]).product(data(x)[i], data(y)[i])
                return seq.sequence(n, self.array_lambda(i, pair))
            n = size(x) + (1 if op == "push" else size(y))
            self.fail_if(n > MAX_INT, path, "E_SIZE", expr.span, name)
            items = (z3.Store(data(x), size(x), y) if op == "push" else
                     self.array_lambda(i, z3.If(i < size(x), data(x)[i], data(y)[i - size(x)])))
            return seq.sequence(n, items)

        if kind in FLOATS and op in ("+", "-", "*", "div"):
            if op == "div":
                self.fail_if(z3.fpIsZero(y), path, "E_DIV_ZERO", expr.span, name)
                if self.divisor_prefix is None:
                    self.divisor_prefix = len(self.failures)
            operation = {"+": z3.fpAdd, "-": z3.fpSub, "*": z3.fpMul, "div": z3.fpDiv}[op]
            return self.checked_float(operation(z3.RNE(), x, y), path, expr.span, name)

        match op:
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
                    # The intermediate quotient can exceed the signed type.
                    return x - quotient * y
                result = quotient
            case _: raise Unproved(f"unsupported operator: {op}")
        self.fail_if(z3.Not(bounded(result, *INTEGER_BOUNDS[kind])), path,
                     "E_OVERFLOW", expr.span, name)
        return result

    def iterations(self, path, n):
        """Use a finite expansion only when it covers the entire reachable domain."""
        n = z3.simplify(n)
        if z3.is_int_value(n):
            if n.as_long() <= UNROLL_LIMIT:
                return max(0, n.as_long())
        else:
            for limit in (4, 12, UNROLL_LIMIT):
                if self.model(z3.And(path, n > limit)) is None:
                    return limit
        # A small witness can still disprove safety. Exclude truncated executions
        # from replay and require an independent coverage proof before success.
        self.incomplete.append(z3.And(path, n > 4))
        return 4

    def iteration(self, expr, args, path, name):
        op, kind = expr.op, expr.kind
        if op == "repeat":
            n, acc = args
            self.fail_if(n < 0, path, "E_COUNT", expr.span, name)
        else:
            xs = args[-1]
            n = size(xs)
            if op == "map":
                # Map has no loop-carried state. A free index witnesses a bad
                # callback, while the result binds that index for all elements.
                i = z3.FreshInt()
                start = len(self.incomplete)
                self.map_indices.append((i, n))
                result = yield expr, [data(xs)[i]], z3.And(path, i >= 0, i < n)
                self.map_indices.pop()
                # Exclude an input from replay if ANY valid index requires
                # truncation, even when the violation is outside this map.
                if len(self.incomplete) > start:
                    truncated = z3.Or(*self.incomplete[start:])
                    self.incomplete[start:] = [z3.Exists(i, truncated)]
                return self.values.sort(kind).sequence(n, self.array_lambda(i, result))
            if op == "fold":
                acc = args[0]
            elif op == "sum":
                acc = fp_literal(kind, 0) if kind in FLOATS else z3.IntVal(0)
            elif op == "find":
                acc = self.values.sort(kind).constructor(1)()
            else:
                items = self.values.empty_data(kind)
                count = z3.IntVal(0)
        for i in range(self.iterations(path, n)):
            self.visit()
            active = i < n
            if op == "repeat":
                inputs = [acc]
            else:
                item = data(xs)[i]
                if op == "sum":
                    if kind in FLOATS:
                        added = z3.fpAdd(z3.RNE(), acc, item)
                        acc = self.checked_float(z3.If(active, added, acc), path, expr.span, name)
                        continue
                    acc = z3.If(active, acc + item, acc)
                    self.fail_if(z3.Not(bounded(acc, *INTEGER_BOUNDS[kind])), path,
                                 "E_OVERFLOW", expr.span, name)
                    continue
                if op == "sort":
                    # Insert the next element into the sorted prefix.
                    previous = items
                    for j in range(i):
                        self.visit()
                        old = items[j]
                        items = z3.Store(items, j, z3.If(old <= item, old, item))
                        item = z3.If(old <= item, item, old)
                    items = z3.If(active, z3.Store(items, i, item), previous)
                    continue
                if op == "find":
                    active = z3.And(active, z3.Not(left(acc)))
                inputs = [acc, item] if op == "fold" else [item]
            result = yield expr, inputs, z3.And(path, active)
            if op in ("fold", "repeat"):
                acc = z3.If(active, result, acc)
            elif op == "find":
                acc = z3.If(z3.And(active, result), self.values.sort(kind).left(item), acc)
            else:
                keep = z3.And(active, result)
                items = z3.If(keep, z3.Store(items, count, item), items)
                count = z3.If(keep, count + 1, count)
        if op in ("filter", "sort"):
            return self.values.sort(kind).sequence(count if op == "filter" else n, items)
        return acc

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
                value = z3.FreshConst(self.values.sort(self.functions[call.value].result.kind))
                continue
            callee = self.functions[call.value]
            active.add(call.value)
            stack.append((callee, self.frame(callee, args, path)))
            value = None

    def model(self, condition, *, prefer_small=False):
        self.check_time()
        solver = z3.Solver()
        solver.add(*self.bounds, condition)
        ms = int((self.deadline - monotonic()) * 1000)
        if ms <= 0:
            raise Unproved("timeout")
        if prefer_small:
            # One witness establishes non-vacuity. Give the quantified
            # uniqueness rules a small model to try, then retry unrestricted
            # before ever declaring a domain empty.
            small = [size(arg) <= 2 for param, arg in zip(self.root.params, self.args)
                     if tag(param.kind) in KEYED]
            if small:
                solver.set(timeout=min(ms, 80))
                if solver.check(*small) == z3.sat:
                    self.check_time()
                    return solver.model()
                self.check_time()
                ms = max(1, int((self.deadline - monotonic()) * 1000))
        solver.set(timeout=ms)
        answer = solver.check()
        self.check_time()
        if answer == z3.unknown:
            raise Unproved(solver.reason_unknown())
        return solver.model() if answer == z3.sat else None

    def replay(self, model, indicators):
        args = [self.values.decode(model, p.kind, a)
                for p, a in zip(self.root.params, self.args, strict=True)]
        # Charge actual allocations across every callback, including those
        # outside the symbolic witness index of a map.
        budget = 1_000_000

        def check_replay(count=0):
            nonlocal budget
            self.check_time()
            budget -= count
            if budget < 0:
                raise Unproved("intermediate collection exceeds replay limit")

        candidates = self.failures[:len(indicators)]
        violation = next(((code, span, name)
                          for flag, (_, code, span, name) in zip(indicators, candidates, strict=True)
                          if z3.is_true(model.eval(flag))), None)
        try:
            execute(self.root, args, self.functions, check=check_replay)
        except Diagnostic as exc:
            self.check_time()
            owner = exc.info.get("fn", self.root.qualified)
            if (exc.code, exc.span, owner) == violation:
                return Result("counterexample", Diagnostic(
                    "E_COUNTEREXAMPLE", exc.span, fn=self.root.qualified, args=args,
                    reason=exc.code, got={"fn": owner, "code": exc.code}))
        raise Unproved("counterexample replay mismatch")

    def check(self):
        self.translate()
        self.check_time()
        incomplete = z3.Or(False, *self.incomplete)
        if self.failures:
            # A quantified predicate may remain symbolic under model.eval.
            # Name each violation so replay can identify the first true one.
            flags = [z3.FreshBool() for _ in self.failures]
            links = [f == item[0] for f, item in zip(flags, self.failures, strict=True)]
            # Try to witness division by zero before bit-blasting the floating
            # quotient. Keep earlier violations for exact first-error replay.
            if self.divisor_prefix is not None:
                n = self.divisor_prefix
                early = self.model(z3.And(z3.Not(incomplete), z3.Or(*flags[:n]), *links[:n]))
                if early is not None:
                    return self.replay(early, flags[:n])
            failure = self.model(z3.And(z3.Not(incomplete), z3.Or(*flags), *links))
            if failure is not None:
                return self.replay(failure, flags)
        if self.incomplete and self.model(incomplete) is not None:
            raise Unproved(f"iteration bound exceeds {UNROLL_LIMIT}")
        if not z3.is_true(self.domain) and self.model(self.domain, prefer_small=True) is None:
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
