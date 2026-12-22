"""Resolve type annotations and acyclic record definitions before function bodies."""
from graphlib import CycleError, TopologicalSorter

from .diagnostics import Diagnostic
from .ops import NUMBERS, INTEGER_BOUNDS
from .types import Compound


def number(node, kind="int"):
    lo, hi = INTEGER_BOUNDS[kind]
    if len(node.text) > 20 or not lo <= int(node.text) <= hi:
        raise Diagnostic("E_RANGE", node.span)
    return int(node.text)


def size(node):
    n = number(node)
    if n < 0:
        raise Diagnostic("E_RANGE", node.span)
    return n


def interval(lo, hi):
    bounds = number(lo), number(hi)
    if bounds[0] > bounds[1]:
        raise Diagnostic("E_RANGE", hi.span)
    return Compound("range", numbers=bounds)


def annotation(node, resolve):
    op, items = node.text, node.children
    if op in NUMBERS or op in ("bool", "str", "bytes"):
        return op
    if op == "range":
        return interval(*items)
    if op == "array":
        return Compound(op, (annotation(items[1], resolve),), (size(items[0]),))
    if op in ("vec", "pair", "opt", "res", "tuple", "dict", "set"):
        return Compound(op, tuple(annotation(c, resolve) for c in items))
    return resolve(node)


def groups(nodes, resolve):
    fields = {}
    previous = None
    for part in nodes:
        if part.tag != "group":
            continue
        ty, *names = part.children
        current = annotation(ty, resolve)
        if current == previous:
            raise Diagnostic("E_REPEAT_TYPE", ty.span, got=str(current))
        previous = current
        for n in names:
            if n.text in fields:
                raise Diagnostic("E_DUP", n.span, got=n.text)
            fields[n.text] = current
    return tuple(fields.items())


def references(node):
    if node.token.kind == "CLASS":
        yield node
    for child in node.children:
        yield from references(child)


class Records:
    def __init__(self, module, tree, imports):
        self.module = module
        self.imports = imports
        self.nodes = {}
        self.local = {}
        for decl in tree.declarations:
            if decl.tag in ("record", "enum"):
                name = decl.children[0]
                if name.text in self.nodes:
                    raise Diagnostic("E_DUP", name.span, got=name.text)
                self.nodes[name.text] = decl
        # A reference to another record starts a separate type tree. Long
        # dependency chains should not consume the host's recursion stack.
        dependencies = {}
        for name, decl in self.nodes.items():
            refs = {}
            for group in decl.children[1:]:
                for ref in references(group):
                    if ref.text not in self.nodes:
                        raise Diagnostic("E_UNKNOWN", ref.span, got=ref.text)
                    refs.setdefault(ref.text, ref)
            dependencies[name] = refs
        try:
            for key in TopologicalSorter(dependencies).static_order():
                label = f"{module}.{key}" if module else key
                decl = self.nodes[key]
                if decl.tag == "enum":
                    names = {}
                    for member in decl.children[1:]:
                        if member.text in names:
                            raise Diagnostic("E_DUP", member.span, got=member.text)
                        names[member.text] = None
                    self.local[key] = Compound("enum", name=label, fields=tuple(names))
                    continue
                fields = groups(decl.children[1:], self.resolve)
                self.local[key] = Compound("record", tuple(t for _, t in fields),
                                           name=label, fields=tuple(n for n, _ in fields))
        except CycleError as exc:
            cycle = exc.args[1]
            closing = dependencies[cycle[1]][cycle[0]]
            raise Diagnostic("E_TYPE_CYCLE", closing.span, got=closing.text) from None

    def resolve(self, node):
        key = node.text
        if "." in key:
            dep, name = key.split(".")
            if dep not in self.imports:
                raise Diagnostic("E_SCOPE", node.span, got=key)
            if name not in self.imports[dep].local:
                raise Diagnostic("E_UNKNOWN", node.span, got=key)
            return self.imports[dep].local[name]
        if key not in self.local:
            raise Diagnostic("E_UNKNOWN", node.span, got=key)
        return self.local[key]

    def type(self, node):
        return annotation(node, self.resolve)

    def exported(self):
        return tuple(self.local[n] for n in self.nodes)
