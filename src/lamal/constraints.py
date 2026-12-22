"""Structural type constraints for incomplete expressions."""
from .diagnostics import Diagnostic
from .ops import FIXED_ITEMS, KEYED, SEQUENCES
from .types import Compound, Expr, Variable, entry_type, spelling, tag


def mismatch(node, expected, actual):
    raise Diagnostic("E_TYPE", node.span, exp=str(expected), got=str(actual))


def complete(kind):
    if isinstance(kind, Variable):
        return False
    if isinstance(kind, Compound) and kind.tag not in ("record", "enum"):
        return all(complete(t) for t in kind.items)
    return True


class Constraints:
    """Bind unknown components without losing the known outer constructor."""

    def __init__(self, module):
        self.module = module
        self.holes = []
        self.bindings = {}
        self.restrictions = {}
        self.maps = []
        self.keys = []

    def add(self, node, expected, scope):
        i = len(self.holes)
        kind = expected or Variable()
        visible = {k: spelling(v.kind, self.module) for k, v in scope.items()}
        self.holes.append((node.span, visible, kind))
        return Expr("?", kind, node.span, value=i)

    def head(self, kind):
        while isinstance(kind, Variable) and kind in self.bindings:
            kind = self.bindings[kind]
        return kind

    def resolve(self, kind):
        kind = self.head(kind)
        # Records have nominal, fully declared types, possibly very deep.
        if not isinstance(kind, Compound) or kind.tag in ("record", "enum"):
            return kind
        return Compound(kind.tag, tuple(self.resolve(t) for t in kind.items), kind.numbers)

    def bind(self, node, var, kind):
        self.bindings[var] = kind
        if var in self.restrictions:
            allowed, item, _ = self.restrictions.pop(var)
            self.require(node, kind, allowed, item)

    def unify(self, node, expected, actual):
        """Unify equal shapes component by component. Keep record identity intact."""
        pending = [(expected, actual)]
        while pending:
            a, b = map(self.head, pending.pop())
            if a == b:
                continue
            if isinstance(a, Variable):
                self.bind(node, a, b)
            elif isinstance(b, Variable):
                self.bind(node, b, a)
            elif (isinstance(a, Compound) and a.tag not in ("record", "enum") and
                  a.tag == tag(b) and a.numbers == b.numbers and len(a.items) == len(b.items)):
                pending.extend(zip(reversed(a.items), reversed(b.items), strict=True))
            else:
                mismatch(node, spelling(self.resolve(expected), self.module),
                         spelling(self.resolve(actual), self.module))

    def require(self, node, kind, allowed, item=None):
        """Restrict the outer type and return the element type for sequences."""
        kind = self.head(kind)
        if isinstance(kind, Variable):
            if kind in self.restrictions:
                previous, element, _ = self.restrictions[kind]
                if not allowed & previous:
                    mismatch(node, "|".join(sorted(allowed)), "|".join(sorted(previous)))
                allowed = allowed & previous
                if item is not None and element is not None:
                    self.unify(node, item, element)
                item = element or item
            if allowed & (SEQUENCES | KEYED):
                item = item or Variable()
            if allowed == {"vec"}:
                self.bind(node, kind, Compound("vec", (item,)))
            elif len(allowed) == 1 and allowed <= FIXED_ITEMS.keys():
                outer, = allowed
                self.bind(node, kind, outer)
                if item is not None:
                    self.unify(node, item, FIXED_ITEMS[outer])
                item = FIXED_ITEMS[outer]
            else:
                self.restrictions[kind] = allowed, item, node
            return item

        if tag(kind) not in allowed:
            mismatch(node, "|".join(sorted(allowed)), spelling(kind, self.module))
        if tag(kind) in KEYED:
            element = entry_type(kind)
            if item is not None:
                self.unify(node, item, element)
            return element
        if tag(kind) in SEQUENCES or kind in FIXED_ITEMS:
            element = FIXED_ITEMS[kind] if kind in FIXED_ITEMS else kind.items[0]
            if item is not None:
                if kind in FIXED_ITEMS:
                    self.unify(node, item, element)
                else:
                    self.unify(node, Compound(kind.tag, (item,), kind.numbers), kind)
            return element

    def key(self, node, kind):
        self.require(node, kind, KEYED)
        if isinstance(kind, Compound):
            return kind.items[0]
        # A later operand can determine whether remove operates on a set
        # or a dictionary. In both cases the key type must still agree.
        key = Variable()
        self.keys.append((node, kind, key))
        return key

    def mapped(self, node, source, item, output):
        source = self.head(source)
        if isinstance(source, Compound):
            return Compound(source.tag, (output,), source.numbers)
        # Equality with a later operand can determine the input shape of a map.
        target = Variable()
        self.require(node, target, SEQUENCES, output)
        self.maps.append((node, source, item, target, output))
        return target

    def finish_sequences(self):
        # A later constraint on an element may rule out strings or bytes.
        for kind, (allowed, item, node) in list(self.restrictions.items()):
            if allowed & FIXED_ITEMS.keys() and item is not None:
                element = self.head(item)
                if not isinstance(element, Variable):
                    excluded = {t for t, e in FIXED_ITEMS.items() if element != e}
                    self.require(node, kind, allowed - excluded, item)

        # A map preserves the container and its length. Traverse from consumers
        # to producers, sharing a type variable per element type in each chain.
        shapes = {}
        for node, source, item, target, output in reversed(self.maps):
            result = self.head(target)
            if isinstance(result, Compound):
                self.unify(node, Compound(result.tag, (item,), result.numbers), source)
            else:
                family = shapes.setdefault(result, {output: result})
                self.unify(node, source, family.setdefault(item, source))
                shapes[self.head(source)] = family

        keys = {}
        for node, source, key in self.keys:
            kind = self.head(source)
            if isinstance(kind, Variable):
                _, element, _ = self.restrictions[kind]
                if tag(self.head(element)) == "pair" or isinstance(self.head(element), Variable):
                    self.unify(node, key, keys.setdefault(kind, key))
                    continue
                # Only a set can expose a non-pair element via to_vec.
                self.unify(node, source, Compound("set", (element,)))
                kind = self.head(source)
            self.unify(node, kind.items[0], key)

    def diagnostics(self):
        self.finish_sequences()
        linked = {}
        kinds = [self.resolve(t) for _, _, t in self.holes]
        for i, kind in enumerate(kinds):
            linked.setdefault(kind, []).append(i)
        for i, (span, scope, _) in enumerate(self.holes):
            kind = kinds[i]
            expected = spelling(kind, self.module) if complete(kind) else None
            d = Diagnostic("E_HOLE", span, hole=i, exp=expected, scope=scope)
            if expected is None and len(linked[kind]) > 1:
                d.info["related"] = [j for j in linked[kind] if j != i]
            yield d
