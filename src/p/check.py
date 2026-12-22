"""Static checking of declarations, expressions, contracts and examples."""
import json

from .declarations import Records, groups, interval, number, size
from .diagnostics import Diagnostic, RUN_CODES
from .ops import ARITHMETIC, ORDER, LOGICAL, EQUALITY, HIGHER, SEQUENCES
from .syntax import Module, Node
from .types import Compound, Example, Expr, Program, Signature, Step, Symbol, spelling, tag


def mismatch(node, expected, actual):
    raise Diagnostic("E_TYPE", node.span, exp=str(expected), got=str(actual))


def arity(node, actual, expected):
    if actual != expected:
        raise Diagnostic("E_ARITY", node.span, exp=expected, got=actual)


def contract(node):
    """Canonical spelling of one expression, without comments."""
    parts = list(map(contract, node.children))
    if node.tag in {"call", "construct"}:
        return "(" + " ".join(parts) + ")"
    if node.tag in {"vec", "array"}:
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


def check_constant(node):
    if node.tag == "atom" and node.token.kind in {"NUMBER", "STRING", "true", "false"}:
        return
    if node.tag in {"vec", "array", "construct"}:
        items = node.children[2 if node.tag == "array" else 1:]
    elif node.text in ("pair", "some", "none", "ok", "err", "bound"):
        items = [c for c in node.children if c.tag not in {"type", "token"}]
    else:
        raise Diagnostic("E_LITERAL", node.span)
    for child in items:
        check_constant(child)


def construct(op, kind, args):
    if op in ("vec", "array", "pair"):
        return list(args)
    if op == "record":
        return dict(zip(kind.fields, args, strict=True))
    if op == "none":
        return {"none": True}
    return {op: args[0]}


def constant(expr):
    if expr.op == "const":
        return expr.value
    return construct(expr.op, expr.kind, [constant(c) for c in expr.args])


class Constraints:
    """Holes whose types must agree share an equivalence class."""
    def __init__(self, module):
        self.module = module
        self.parent = []
        self.types = {}
        self.holes = []

    def root(self, i):
        while i != self.parent[i]:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def add(self, node, expected, scope):
        i = len(self.parent)
        self.parent.append(i)
        self.types[i] = expected
        self.holes.append((node.span, {k: spelling(v.kind, self.module) for k, v in scope.items()}))
        return Expr("?", expected or "", node.span, value=i, variable=i)

    def unify(self, a, b):
        if a.kind or a.variable is None:
            return a.kind or b.kind, None
        left = self.root(a.variable)
        if b.kind:
            self.types[left] = b.kind
            return b.kind, None
        if b.variable is not None:
            self.parent[self.root(b.variable)] = left
        return "", left

    def diagnostics(self):
        linked = {}
        for i in range(len(self.holes)):
            linked.setdefault(self.root(i), []).append(i)
        for i, (span, scope) in enumerate(self.holes):
            root = self.root(i)
            kind = self.types[root]
            d = Diagnostic("E_HOLE", span, hole=i, exp=spelling(kind, self.module) or None, scope=scope)
            if not kind and len(linked[root]) > 1:
                d.info["related"] = [j for j in linked[root] if j != i]
            yield d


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
        expr = self.infer(node, expected or None)
        if expected and expr.kind and expr.kind != expected:
            mismatch(expr, spelling(expected, self.module), spelling(expr.kind, self.module))
        return expr

    def infer(self, node, expected):
        op, parts, span = node.text, node.children, node.span
        if op == "?":
            return self.constraints.add(node, expected, self.scope)
        if node.token.kind == "NUMBER":
            return Expr("const", "int", span, value=number(node))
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
                inputs = kind.items
            arity(target, len(items), len(inputs))
            args = tuple(self.expression(item, t) for item, t in zip(items, inputs))
            return Expr("call" if key else "record", kind, target.span, args, key)
        if op in ARITHMETIC | ORDER:
            kind = "int" if op in ARITHMETIC else "bool"
            return Expr(op, kind, span, tuple(self.expression(a, "int") for a in parts))
        if op in LOGICAL:
            return Expr(op, "bool", span, tuple(self.expression(a, "bool") for a in parts))
        if op in EQUALITY | {"if"}:
            choice = op == "if"
            prefix = (self.expression(parts[0], "bool"),) if choice else ()
            want = expected if choice else None
            a = self.expression(parts[-2], want)
            b = self.expression(parts[-1], want or a.kind or None)
            shared, variable = self.constraints.unify(a, b)
            return Expr(op, shared if choice else "bool", span, prefix + (a, b),
                        variable=variable if choice else None)
        if op in {"bound", "fit"}:
            limits = interval(*parts[:2])
            if op == "bound":
                n = number(parts[2])
                if not limits.numbers[0] <= n <= limits.numbers[1]:
                    raise Diagnostic("E_RANGE", parts[2].span)
                return Expr("const", limits, span, value=n)
            return Expr(op, Compound("opt", (limits,)), span, (self.expression(parts[2], "int"),))
        if op == "wide":
            x = self.operand(parts[0], {"range"})
            return Expr(op, "int", span, (x,))
        if op in {"first", "second", "field"}:
            field = op == "field"
            x = self.operand(parts[-1], {"record" if field else "pair"})
            index = int(op == "second")
            if x.kind and field:
                if parts[0].text not in x.kind.fields:
                    raise Diagnostic("E_FIELD", parts[0].span, got=parts[0].text)
                index = x.kind.fields.index(parts[0].text)
            return Expr("project", x.kind.items[index] if x.kind else "", span, (x,), index)
        if op in {"pair", "some"}:
            outer = "pair" if op == "pair" else "opt"
            hints = expected.items if tag(expected) == outer else [None] * len(parts)
            args = tuple(self.expression(n, t) for n, t in zip(parts, hints))
            kind = Compound(outer, tuple(a.kind for a in args)) if all(a.kind for a in args) else ""
            return Expr(op, kind, span, args)
        if op == "none":
            return Expr(op, Compound("opt", (self.records.type(parts[0]),)), span)
        if op in ("ok", "err"):
            kind = Compound("res", tuple(self.records.type(n) for n in parts[:2]))
            return Expr(op, kind, span, (self.expression(parts[2], kind.items[int(op == "err")]),))
        if op == "match":
            return self.match(node, expected)
        if node.tag in ("vec", "array"):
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
        return self.collection(node, expected)

    def operand(self, node, allowed, hint=None):
        x = self.expression(node, hint)
        if x.kind and tag(x.kind) not in allowed:
            mismatch(x, "|".join(sorted(allowed)), x.kind)
        return x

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
        want = expected or a.kind
        b = self.expression(parts[4], want) if option else arm(5, want)
        result, variable = self.constraints.unify(a, b)
        return Expr("match", result, node.span, (value, a, b), tuple(symbols), variable)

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
            xs = self.operand(parts[-1], SEQUENCES, hint)
            if xs.kind and xs.kind.items[0] != item:
                mismatch(xs, Compound(xs.kind.tag, (item,), xs.kind.numbers), xs.kind)
            args += (xs,)
            if op == "map":
                result = Compound(xs.kind.tag, (sig.ret,), xs.kind.numbers) if xs.kind else ""
            elif op == "fold":
                result = acc
            else:
                result = Compound("opt" if op == "find" else "vec", (item,))
        return Expr(op, result, node.span, args, key)

    def collection(self, node, expected):
        op, parts = node.text, node.children
        allowed = SEQUENCES
        hint = None
        if op in {"len", "at", "concat"}:
            allowed = SEQUENCES | {"str"}
        if op in {"push", "concat", "fix"}:
            allowed = {"vec", "str"} if op == "concat" else {"vec"}
            if op != "fix" and tag(expected) in allowed:
                hint = expected
        if op == "to_vec":
            allowed = {"array"}
        if op == "sort" and tag(expected) in SEQUENCES:
            hint = expected
        x = self.operand(parts[int(op == "fix")], allowed, hint)
        kind = x.kind
        item = "str" if kind == "str" else kind.items[0] if kind else ""
        args = (x,)
        if op == "len":
            result = "int"
        elif op == "at":
            args += (self.expression(parts[1], "int"),)
            result = Compound("opt", (item,)) if item else ""
        elif op in {"push", "concat"}:
            y = self.expression(parts[1], item if op == "push" else kind)
            args += (y,)
            result = kind
        elif op == "to_vec":
            result = Compound("vec", (item,)) if item else ""
        elif op == "fix":
            n = size(parts[0])
            result = Compound("opt", (Compound("array", (item,), (n,)),)) if item else ""
        elif op == "zip":
            y = self.operand(parts[1], SEQUENCES)
            args += (y,)
            result = (Compound("vec", (Compound("pair", (item, y.kind.items[0])),))
                      if item and y.kind else "")
        elif op in {"sum", "sort"}:
            if item and item != "int":
                mismatch(x, Compound(kind.tag, ("int",), kind.numbers), kind)
            result = "int" if op == "sum" else kind
        else:
            raise Diagnostic("E_UNSUPPORTED", node.span, got=op, reason="0.3")
        return Expr(op, result, node.span, args)

    def test(self, node, result):
        items = node.children
        failure = items[-1] if items and items[-1].tag == "failure" else None
        arity(node, len(items), len(self.params) + 1)
        constants = items[:-1] if failure else items
        for item in constants:
            check_constant(item)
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
