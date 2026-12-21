"""Static checking. Every complete scalar expression has a known type."""
from .diagnostics import Diagnostic, RUN_CODES
from .ops import ARITHMETIC, ORDER, LOGICAL, EQUALITY, MIN_INT, MAX_INT
from .syntax import Module, Node
from .types import Example, Expr, Program, Signature, Step, Symbol


def unsupported(node: Node):
    raise Diagnostic("E_UNSUPPORTED", node.span, got=node.text, reason="0.2")


def scalar(node):
    if node.text not in {"int", "bool"}:
        unsupported(node)
    return node.text


def literal(node):
    if node.token.kind == "NUMBER":
        if len(node.text) > 11 or not MIN_INT <= int(node.text) <= MAX_INT:
            raise Diagnostic("E_RANGE", node.span)
        return Expr("const", "int", node.span, value=int(node.text))
    if node.text in {"true", "false"}:
        return Expr("const", "bool", node.span, value=node.text == "true")
    raise Diagnostic("E_LITERAL", node.span)


def require(expr, expected):
    if expected and expr.kind and expr.kind != expected:
        raise Diagnostic("E_TYPE", expr.span, exp=expected, got=expr.kind)
    return expr


def contract(node):
    """Canonical spelling for a checked scalar interface, without comments."""
    if node.tag == "call":
        return "(" + " ".join(map(contract, node.children)) + ")"
    return " ".join([node.text, *map(contract, node.children)])


def signatures(module: Module) -> dict[str, Signature]:
    result = {}
    for node in module.declarations:
        if node.tag == "use":
            continue
        if node.tag != "fn":
            unsupported(node)
        ret, name, *sections = node.children
        if name.text in result:
            raise Diagnostic("E_DUP", name.span, got=name.text)
        output = scalar(ret)
        args, previous = {}, None
        conditions = {}
        for part in sections:
            if part.tag == "group":
                ty, *names = part.children
                current = scalar(ty)
                if current == previous:
                    raise Diagnostic("E_REPEAT_TYPE", ty.span, got=current)
                previous = current
                for n in names:
                    if n.text in args:
                        raise Diagnostic("E_DUP", n.span, got=n.text)
                    args[n.text] = current
            elif part.tag in ("in", "out"):
                conditions[part.tag] = contract(part.children[0])
        result[name.text] = Signature(name.text, tuple(args.items()), output,
                                      conditions.get("in"), conditions.get("out"))
    return result


class Constraints:
    """Each hole starts its own equivalence class. Only equal result types unify."""
    def __init__(self):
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
        self.holes.append((node.span, {k: v.kind for k, v in scope.items()}))
        return Expr("?", expected or "", node.span, value=i, variable=i)

    def unify(self, a, b):
        if a.kind:
            return a.kind, None
        left = self.root(a.variable)
        if b.kind:
            self.types[left] = b.kind
            return b.kind, None
        self.parent[self.root(b.variable)] = left
        return "", left

    def diagnostics(self):
        groups = {}
        for i in range(len(self.holes)):
            groups.setdefault(self.root(i), []).append(i)
        for i, (span, scope) in enumerate(self.holes):
            root = self.root(i)
            kind = self.types[root]
            d = Diagnostic("E_HOLE", span, hole=i, exp=kind, scope=scope)
            if not kind and len(groups[root]) > 1:
                d.info["related"] = [j for j in groups[root] if j != i]
            yield d


class Checker:
    def __init__(self, module, visible, constraints):
        self.module = module
        self.visible = visible
        self.constraints = constraints
        self.scope = {}
        self.locals = set()
        self.params = []

    def bind(self, name, kind):
        if name.text in self.scope:
            raise Diagnostic("E_DUP", name.span, got=name.text)
        symbol = Symbol(len(self.scope), name.text, kind)
        self.scope[name.text] = symbol
        return symbol

    def expression(self, node: Node, expected=None) -> Expr:
        op = node.text
        if node.tag == "call":
            target, *items = node.children
            if "." in target.text:
                module, name = target.text.split(".")
                if module == self.module or module not in self.visible:
                    raise Diagnostic("E_SCOPE", target.span, got=target.text)
            else:
                module, name = self.module, target.text
            sig = self.visible[module].get(name)
            if sig is None:
                raise Diagnostic("E_UNKNOWN", target.span, got=target.text)
            if len(items) != len(sig.args):
                raise Diagnostic("E_ARITY", target.span, exp=len(sig.args), got=len(items))
            args = tuple(self.expression(item, t) for item, (_, t) in zip(items, sig.args))
            key = f"{module}.{name}" if module else name
            return require(Expr("call", sig.ret, target.span, args, key), expected)
        if op == "?":
            return self.constraints.add(node, expected, self.scope)
        if node.token.kind in {"NUMBER", "true", "false"}:
            return require(literal(node), expected)
        if node.token.kind in {"NAME", "result"}:
            if op not in self.scope:
                code = "E_SCOPE" if op == "result" or op in self.locals else "E_UNKNOWN"
                raise Diagnostic(code, node.span, got=op)
            sym = self.scope[op]
            return require(Expr("ref", sym.kind, node.span, value=sym), expected)

        if op in ARITHMETIC | ORDER:
            kind = "int" if op in ARITHMETIC else "bool"
            args = tuple(self.expression(a, "int") for a in node.children)
        elif op in LOGICAL:
            kind = "bool"
            args = tuple(self.expression(a, "bool") for a in node.children)
        elif op in EQUALITY | {"if"}:
            choice = op == "if"
            prefix = (self.expression(node.children[0], "bool"),) if choice else ()
            want = expected if choice else None
            a = self.expression(node.children[-2], want)
            b = self.expression(node.children[-1], want or a.kind or None)
            shared, variable = self.constraints.unify(a, b)
            kind = shared if choice else "bool"
            args = prefix + (a, b)
            return require(Expr(op, kind, node.span, args,
                                variable=variable if choice else None), expected)
        else:
            unsupported(node)
        return require(Expr(op, kind, node.span, args), expected)

    def test(self, node, result):
        items = node.children
        failure = items[-1] if items and items[-1].tag == "failure" else None
        count = len(self.params) + 1
        if len(items) != count:
            raise Diagnostic("E_ARITY", node.span, exp=count, got=len(items))
        constants = items[:-1] if failure else items
        for item in constants:
            if item.token.kind not in {"NUMBER", "true", "false"}:
                raise Diagnostic("E_LITERAL", item.span)
        if failure and failure.text not in RUN_CODES:
            raise Diagnostic("E_FAIL_CODE", failure.span, got=failure.text)
        values = [require(literal(item), param.kind).value
                  for item, param in zip(constants, [*self.params, result])]
        if failure:
            values.append(failure.text)
        return Example(node.span, tuple(values[:-1]), values[-1])

    def function(self, node):
        ret, name, *sections = node.children
        signature = self.visible[self.module][name.text]
        kind = signature.ret
        steps, tests = [], []
        for part in sections:
            tag = part.tag
            if tag == "group":
                ty, *names = part.children
                for n in names:
                    self.params.append(self.bind(n, ty.text))
            elif tag == "let":
                ty, n, init = part.children
                local_type = scalar(ty)
                expr = self.expression(init, local_type)
                symbol = self.bind(n, local_type)
                self.locals.add(n.text)
                steps.append(Step(tag, part.span, expr, symbol))
            elif tag == "return":
                expr = self.expression(part.children[0], kind)
                result = Symbol(len(self.scope), "result", kind)
                steps.append(Step(tag, part.span, expr, result))
                self.scope = {s.name: s for s in (*self.params, result)}
            elif tag in {"in", "assert", "out"}:
                steps.append(Step(tag, part.span, self.expression(part.children[0], "bool")))
            elif tag == "test":
                tests.append(self.test(part, result))
        return Program(name.text, name.span, tuple(self.params), tuple(steps), result,
                       tuple(tests), self.module)


def bodies(name, module, visible):
    constraints = Constraints()
    functions = tuple(Checker(name, visible, constraints).function(node)
                      for node in module.declarations if node.tag == "fn")
    return functions, tuple(constraints.diagnostics())


def check(module: Module) -> Program:
    """Convenience API for a single in-memory function without imports."""
    if len(module.declarations) != 1 or module.declarations[0].tag != "fn":
        raise ValueError("use Session for a module graph")
    functions, holes = bodies("", module, {"": signatures(module)})
    if holes:
        raise holes[0]
    return functions[0]
