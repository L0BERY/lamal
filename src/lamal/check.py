"""Static checking of declarations, expressions, contracts and examples."""
import json

from . import floating
from .constraints import Constraints, mismatch
from .declarations import Records, groups, interval, number, size
from .diagnostics import Diagnostic, RUN_CODES
from .ops import (ARITHMETIC, ORDER, LOGICAL, EQUALITY, HIGHER, INTEGERS, FLOATS,
                  KEYED, NUMBERS, SEQUENCES, valid_hex)
from .syntax import Module, Node
from .types import Compound, Example, Expr, Program, Signature, Step, Symbol, Variable, entry_type, tag
from .values import Keyed


def arity(node, actual, expected):
    if actual != expected:
        raise Diagnostic("E_ARITY", node.span, exp=expected, got=actual)


def contract(node):
    """Canonical spelling of one expression, without comments."""
    parts = list(map(contract, node.children))
    if node.tag in {"call", "construct"}:
        return "(" + " ".join(parts) + ")"
    if node.tag == "type" and node.text == "tuple":
        return "[tuple " + " ".join(parts) + "]"
    if node.tag in {"vec", "array", "dict", "set", "tuple"}:
        return "[" + " ".join([node.tag, *parts]) + "]"
    if node.tag in {"some_match", "ok_match"}:
        parts.insert(4, "none" if node.tag == "some_match" else "err")
        parts.insert(1, "some" if node.tag == "some_match" else "ok")
    return " ".join([node.text, *parts])


def signatures(module, records):
    result = {}
    for node in module.declarations:
        if node.tag != "fn":
            continue
        ret, name, *sections = node.children
        if name.text in result:
            raise Diagnostic("E_DUP", name.span, got=name.text)
        output = records.type(ret)
        args = groups(sections, records.resolve)
        conditions = {p.tag: contract(p.children[0]) for p in sections if p.tag in ("in", "out")}
        result[name.text] = Signature(name.text, args, output,
                                      conditions.get("in"), conditions.get("out"))
    return result


def real(node, kind, span):
    try:
        return Expr("const", kind, span, value=floating.literal(kind, node.text))
    except OverflowError:
        raise Diagnostic("E_RANGE", node.span) from None


def check_constant(node, records):
    if node.tag == "atom" and node.token.kind in {"NUMBER", "REAL", "STRING", "true", "false"}:
        return
    if node.text in INTEGERS and node.children[0].token.kind == "NUMBER":
        return
    if node.text in FLOATS and node.children[0].token.kind in {"NUMBER", "REAL"}:
        return
    if node.text == "bytes" and node.children[0].token.kind == "STRING":
        return
    if node.tag == "construct" and records.resolve(node.children[0]).tag == "enum":
        # A member is a name in the enum, never a reference to a variable.
        return
    if node.tag in {"vec", "array", "construct", "dict", "set", "tuple"}:
        start = {"array": 2, "dict": 2, "tuple": 0}.get(node.tag, 1)
        items = node.children[start:]
    elif node.text in ("pair", "some", "none", "ok", "err", "bound"):
        items = [c for c in node.children if c.tag not in {"type", "token"}]
    else:
        raise Diagnostic("E_LITERAL", node.span)
    for child in items:
        check_constant(child, records)


def construct(op, kind, args, check=None):
    if op in KEYED:
        result = Keyed(op)
        for item in args:
            result.add(item, check)
        return result
    if op in ("vec", "array", "pair", "tuple"):
        return list(args)
    if op == "record":
        return dict(zip(kind.fields, args, strict=True))
    if op == "none":
        return {"none": True}
    return {op: args[0]}


def constant(expr):
    if expr.op == "const":
        return list(bytes.fromhex(expr.value)) if expr.kind == "bytes" else expr.value
    return construct(expr.op, expr.kind, [constant(c) for c in expr.args])


class Checker:
    def __init__(self, module, visible, constraints, records):
        self.module = module
        self.visible = visible
        self.constraints = constraints
        self.records = records
        self.scope = {}
        self.locals = set()
        self.params = []
        self.uid = 0

    def bind(self, name, kind):
        if name.text in self.scope:
            raise Diagnostic("E_DUP", name.span, got=name.text)
        symbol = Symbol(self.uid, name.text, kind)
        self.uid += 1
        self.scope[name.text] = symbol
        return symbol

    def resolve(self, target):
        if "." in target.text:
            module, name = target.text.split(".")
            if module == self.module or module not in self.visible:
                raise Diagnostic("E_SCOPE", target.span, got=target.text)
        else:
            module, name = self.module, target.text
        sig = self.visible[module].get(name)
        if sig is None:
            raise Diagnostic("E_UNKNOWN", target.span, got=target.text)
        return (f"{module}.{name}" if module else name), sig

    def expression(self, node: Node, expected=None) -> Expr:
        expected = self.constraints.head(expected)
        expr = self.infer(node, expected)
        if expected is not None:
            self.constraints.unify(expr, expected, expr.kind)
        return expr

    def infer(self, node, expected):
        op, parts, span = node.text, node.children, node.span
        if op == "?":
            return self.constraints.add(node, expected, self.scope)
        if node.token.kind == "NUMBER":
            return Expr("const", "int", span, value=number(node))
        if node.token.kind == "REAL":
            return real(node, "f64", span)
        if node.token.kind == "STRING":
            return Expr("const", "str", span, value=json.loads(op))
        if op in ("true", "false"):
            return Expr("const", "bool", span, value=op == "true")
        if node.token.kind in {"NAME", "result"}:
            if op not in self.scope:
                code = "E_SCOPE" if op == "result" or op in self.locals else "E_UNKNOWN"
                raise Diagnostic(code, span, got=op)
            sym = self.scope[op]
            return Expr("ref", sym.kind, span, value=sym)
        if node.tag in {"call", "construct"}:
            target, *items = parts
            if node.tag == "call":
                key, sig = self.resolve(target)
                kind, inputs = sig.ret, [t for _, t in sig.args]
            else:
                key = None
                kind = self.records.resolve(target)
                if kind.tag == "enum":
                    arity(target, len(items), 1)
                    member = items[0]
                    if member.token.kind != "NAME" or member.text not in kind.fields:
                        raise Diagnostic("E_FIELD", member.span, got=member.text)
                    return Expr("const", kind, target.span, value=member.text)
                inputs = kind.items
            arity(target, len(items), len(inputs))
            args = tuple(self.expression(item, t) for item, t in zip(items, inputs))
            return Expr("call" if key else "record", kind, target.span, args, key)
        if op == "bytes":
            if parts[0].token.kind == "STRING":
                text = json.loads(parts[0].text)
                if not valid_hex(text):
                    raise Diagnostic("E_LITERAL", parts[0].span, exp="lowercase hex byte pairs")
                return Expr("const", "bytes", span, value=text)
            x = self.expression(parts[0])
            self.constraints.require(x, x.kind, SEQUENCES, "u8")
            return Expr("to_bytes", "bytes", span, (x,))
        if op in NUMBERS:
            if op in FLOATS and parts[0].token.kind in {"NUMBER", "REAL"}:
                return real(parts[0], op, span)
            # Parse typed literals directly, without passing through int32.
            if parts[0].token.kind == "NUMBER":
                return Expr("const", op, span, value=number(parts[0], op))
            x = self.expression(parts[0])
            self.constraints.require(x, x.kind, NUMBERS)
            return Expr("cast", op, span, (x,))
        if op in ARITHMETIC | ORDER:
            allowed = INTEGERS if op == "mod" else NUMBERS
            hint = expected if op in ARITHMETIC and expected in allowed else None
            x = self.expression(parts[0], hint)
            self.constraints.require(x, x.kind, allowed)
            y = self.expression(parts[1], x.kind)
            return Expr(op, x.kind if op in ARITHMETIC else "bool", span, (x, y))
        if op in LOGICAL:
            return Expr(op, "bool", span, tuple(self.expression(a, "bool") for a in parts))
        if op in EQUALITY | {"if"}:
            choice = op == "if"
            prefix = (self.expression(parts[0], "bool"),) if choice else ()
            want = expected if choice else None
            a = self.expression(parts[-2], want)
            b = self.expression(parts[-1], a.kind)
            return Expr(op, a.kind if choice else "bool", span, prefix + (a, b))
        if op in {"bound", "fit"}:
            limits = interval(*parts[:2])
            if op == "bound":
                n = number(parts[2])
                if not limits.numbers[0] <= n <= limits.numbers[1]:
                    raise Diagnostic("E_RANGE", parts[2].span)
                return Expr("const", limits, span, value=n)
            return Expr(op, Compound("opt", (limits,)), span, (self.expression(parts[2], "int"),))
        if op == "wide":
            x = self.expression(parts[0])
            self.constraints.require(x, x.kind, {"range"})
            return Expr(op, "int", span, (x,))
        if op in {"first", "second", "field", "nth"}:
            x = self.expression(parts[-1])
            kind = self.constraints.head(x.kind)
            index = int(op == "second")
            if op == "nth":
                index = size(parts[0])
                self.constraints.require(x, kind, {"tuple"})
                if isinstance(kind, Variable):
                    return Expr("project", Variable(), span, (x,), index)
                if index >= len(kind.items):
                    raise Diagnostic("E_RANGE", parts[0].span)
            elif op == "field":
                self.constraints.require(x, kind, {"record"})
                if isinstance(kind, Variable):
                    return Expr("project", Variable(), span, (x,), index)
                if parts[0].text not in kind.fields:
                    raise Diagnostic("E_FIELD", parts[0].span, got=parts[0].text)
                index = kind.fields.index(parts[0].text)
            elif isinstance(kind, Variable):
                pair = Compound("pair", (Variable(), Variable()))
                self.constraints.unify(x, pair, kind)
                kind = pair
            else:
                self.constraints.require(x, kind, {"pair"})
            return Expr("project", kind.items[index], span, (x,), index)
        if op in {"pair", "some"} or node.tag == "tuple":
            outer = "tuple" if node.tag == "tuple" else "pair" if op == "pair" else "opt"
            hints = [None] * len(parts)
            if tag(expected) == outer and len(expected.items) == len(parts):
                hints = expected.items
            args = tuple(self.expression(n, t) for n, t in zip(parts, hints))
            kind = Compound(outer, tuple(a.kind for a in args))
            return Expr("tuple" if outer == "tuple" else op, kind, span, args)
        if op == "none":
            return Expr(op, Compound("opt", (self.records.type(parts[0]),)), span)
        if op in ("ok", "err"):
            kind = Compound("res", tuple(self.records.type(n) for n in parts[:2]))
            return Expr(op, kind, span, (self.expression(parts[2], kind.items[int(op == "err")]),))
        if op == "match":
            return self.match(node, expected)
        if node.tag == "dict":
            kind = Compound("dict", tuple(self.records.type(n) for n in parts[:2]))
            if len(parts) % 2:
                raise Diagnostic("E_LENGTH", span, exp="key/value pairs", got=len(parts) - 2)
            return Expr("dict", kind, span, tuple(
                self.entry(kind, parts[i:i+2]) for i in range(2, len(parts), 2)))
        if node.tag in ("vec", "array", "set"):
            fixed = node.tag == "array"
            count = (size(parts[0]),) if fixed else ()
            item = self.records.type(parts[int(fixed)])
            items = parts[1 + int(fixed):]
            if fixed and len(items) != count[0]:
                raise Diagnostic("E_LENGTH", span, exp=count[0], got=len(items))
            return Expr(node.tag, Compound(node.tag, (item,), count), span,
                        tuple(self.expression(i, item) for i in items))
        if op in HIGHER:
            return self.iteration(node, expected)
        if op in {"has", "lookup", "put", "insert", "remove"}:
            return self.keyed(node, expected)
        return self.collection(node, expected)

    def entry(self, kind, parts):
        args = tuple(self.expression(n, t) for n, t in zip(parts, kind.items, strict=True))
        return Expr("pair", entry_type(kind), parts[0].span, args)

    def keyed(self, node, expected):
        op, parts = node.text, node.children
        hint = None
        if op in ("put", "lookup"):
            hint = Compound("dict", (Variable(), Variable()))
        elif op == "insert":
            hint = Compound("set", (Variable(),))
        if op in ("put", "insert", "remove") and tag(expected) in KEYED:
            if hint:
                self.constraints.unify(node, expected, hint)
            hint = expected
        x = self.expression(parts[0], hint)
        kind = self.constraints.head(x.kind)
        key = self.constraints.key(x, kind)
        if op == "put":
            arg = self.entry(kind, parts[1:])
        else:
            arg = self.expression(parts[1], key)
        result = kind
        if op == "has":
            result = "bool"
        elif op == "lookup":
            result = Compound("opt", (kind.items[1],))
        return Expr(op, result, node.span, (x, arg))

    def match(self, node, expected):
        parts = node.children
        option = node.tag == "some_match"
        items = tuple(self.records.type(parts[i]) for i in ((1,) if option else (1, 4)))
        kind = Compound("opt" if option else "res", items)
        value = self.expression(parts[0], kind)
        symbols = []

        def arm(i, want):
            sym = self.bind(parts[i], items[len(symbols)])
            symbols.append(sym)
            body = self.expression(parts[i+1], want)
            del self.scope[sym.name]
            return body

        a = arm(2, expected)
        b = self.expression(parts[4], a.kind) if option else arm(5, a.kind)
        return Expr("match", a.kind, node.span, (value, a, b), tuple(symbols))

    def iteration(self, node, expected):
        op = node.text
        target, *parts = node.children
        key, sig = self.resolve(target)
        arity(target, len(sig.args), 2 if op == "fold" else 1)
        acc, item = sig.args[0][1], sig.args[-1][1]
        if op in ("filter", "find") and sig.ret != "bool":
            mismatch(target, "bool", sig.ret)
        if op in ("fold", "repeat") and sig.ret != acc:
            mismatch(target, acc, sig.ret)
        if op == "repeat":
            args = (self.expression(parts[0], "int"), self.expression(parts[1], acc))
            result = acc
        else:
            args = (self.expression(parts[0], acc),) if op == "fold" else ()
            hint = None
            if op == "map" and tag(expected) in SEQUENCES:
                hint = Compound(expected.tag, (item,), expected.numbers)
            xs = self.expression(parts[-1], hint)
            self.constraints.require(xs, xs.kind, SEQUENCES, item)
            args += (xs,)
            if op == "map":
                result = self.constraints.mapped(xs, xs.kind, item, sig.ret)
            elif op == "fold":
                result = acc
            else:
                result = Compound("opt" if op == "find" else "vec", (item,))
        return Expr(op, result, node.span, args, key)

    def collection(self, node, expected):
        op, parts = node.text, node.children
        allowed = SEQUENCES
        hint = None
        if op in {"len", "at"}:
            allowed = SEQUENCES | {"str", "bytes"}
            if op == "len":
                allowed |= KEYED
        elif op == "concat":
            allowed = {"vec", "str", "bytes"}
        elif op == "push":
            allowed = {"vec", "bytes"}
        elif op == "fix":
            allowed = {"vec"}
        elif op == "to_vec":
            allowed = {"array", "bytes"} | KEYED
        if op in {"push", "concat", "sort"} and tag(expected) in allowed:
            hint = expected
        if op == "fix":
            n = size(parts[0])
        x = self.expression(parts[int(op == "fix")], hint)
        want = expected if op == "sum" and expected in NUMBERS else None
        item = self.constraints.require(x, x.kind, allowed, want)
        if op in {"sum", "sort"}:
            self.constraints.require(x, item, NUMBERS)
        args = (x,)
        if op == "sum":
            result = item
        elif op == "len":
            result = "int"
        elif op == "at":
            args += (self.expression(parts[1], "int"),)
            result = Compound("opt", (item,))
        elif op in {"push", "concat"}:
            args += (self.expression(parts[1], item if op == "push" else x.kind),)
            result = x.kind
        elif op == "to_vec":
            result = Compound("vec", (item,))
        elif op == "fix":
            result = Compound("opt", (Compound("array", (item,), (n,)),))
        elif op == "zip":
            y = self.expression(parts[1])
            other = self.constraints.require(y, y.kind, SEQUENCES)
            args += (y,)
            result = Compound("vec", (Compound("pair", (item, other)),))
        elif op == "sort":
            result = x.kind
        else:
            raise Diagnostic("E_UNSUPPORTED", node.span, got=op, reason="0.3")
        return Expr(op, result, node.span, args)

    def test(self, node, result):
        items = node.children
        failure = items[-1] if items and items[-1].tag == "failure" else None
        arity(node, len(items), len(self.params) + 1)
        constants = items[:-1] if failure else items
        for item in constants:
            check_constant(item, self.records)
        if failure and failure.text not in RUN_CODES:
            raise Diagnostic("E_FAIL_CODE", failure.span, got=failure.text)
        values = [constant(self.expression(item, param.kind))
                  for item, param in zip(constants, [*self.params, result])]
        if failure:
            values.append(failure.text)
        return Example(node.span, tuple(values[:-1]), values[-1], bool(failure))

    def function(self, node):
        _, name, *sections = node.children
        signature = self.visible[self.module][name.text]
        params = dict(signature.args)
        steps, tests = [], []
        for part in sections:
            if part.tag == "group":
                for n in part.children[1:]:
                    self.params.append(self.bind(n, params[n.text]))
            elif part.tag == "let":
                ty, n, init = part.children
                kind = self.records.type(ty)
                expr = self.expression(init, kind)
                symbol = self.bind(n, kind)
                self.locals.add(n.text)
                steps.append(Step(part.tag, part.span, expr, symbol))
            elif part.tag == "return":
                expr = self.expression(part.children[0], signature.ret)
                result = Symbol(self.uid, "result", signature.ret)
                self.uid += 1
                steps.append(Step(part.tag, part.span, expr, result))
                self.scope = {s.name: s for s in (*self.params, result)}
            elif part.tag in {"in", "assert", "out"}:
                steps.append(Step(part.tag, part.span, self.expression(part.children[0], "bool")))
            elif part.tag == "test":
                tests.append(self.test(part, result))
        return Program(name.text, name.span, tuple(self.params), tuple(steps), result,
                       tuple(tests), self.module)


def bodies(name, module, visible, records):
    constraints = Constraints(name)
    functions = tuple(Checker(name, visible, constraints, records).function(node)
                      for node in module.declarations if node.tag == "fn")
    return functions, tuple(constraints.diagnostics())


def check(module: Module) -> Program:
    """Convenience API for a single in-memory function without imports."""
    records = Records("", module, {})
    functions, holes = bodies("", module, {"": signatures(module, records)}, records)
    if holes:
        raise holes[0]
    if len(functions) != 1:
        raise ValueError("use Session for a module graph")
    return functions[0]
