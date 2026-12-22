"""Typed SMT values for the contract verifier. Sequences have a logical length."""
from itertools import count
import struct

from .ops import FLOATS, INTEGER_BOUNDS, KEYED, MAX_INT, MIN_INT
from .types import entry_type, tag

try:
    import z3
except (ImportError, OSError):
    z3 = None


class Unproved(Exception):
    """The program or analysis exceeded the current proof profile."""


def bounded(value, lo=MIN_INT, hi=MAX_INT):
    return z3.And(value >= lo, value <= hi)


def item_type(kind):
    if kind == "bytes":
        return "u8"
    if tag(kind) in KEYED:
        return entry_type(kind)
    return "codepoint" if kind == "str" else kind.items[0]


def fp_literal(kind, value):
    """Preserve the exact IEEE bits, including the smallest subnormal."""
    raw = struct.pack(">f" if kind == "f32" else ">d", value)
    bits = z3.BitVecVal(int.from_bytes(raw, "big"), len(raw) * 8)
    return z3.fpBVToFP(bits, z3.Float32() if kind == "f32" else z3.Float64())


def finite(x):
    return z3.Not(z3.Or(z3.fpIsNaN(x), z3.fpIsInf(x)))


def size(value):
    return field(value, 0)


def data(value):
    return field(value, 1)


def field(value, index):
    return value.sort().accessor(0, index)(value)


def entry_key(kind, entry):
    return field(entry, 0) if kind.tag == "dict" else entry


def left(value):
    return value.sort().recognizer(0)(value)


def payload(value, side):
    return value.sort().accessor(side, 0)(value)


def indexed(n, predicate):
    """Constrain exactly the logical prefix, never the unused array tail."""
    n = z3.simplify(n)
    if z3.is_int_value(n) and n.as_long() <= 16:
        return z3.And(True, *(predicate(i) for i in range(n.as_long())))
    i = z3.FreshInt()
    return z3.ForAll([i], z3.Implies(z3.And(i >= 0, i < n), predicate(i)))


_ids = count()


class Values:
    def __init__(self, visit):
        self.visit = visit
        self.sorts = {}
        self.replay_budget = 4096

    def sort(self, kind):
        t = tag(kind)
        if t in INTEGER_BOUNDS or t in ("range", "enum", "codepoint"):
            return z3.IntSort()
        if t == "bool":
            return z3.BoolSort()
        if t in FLOATS:
            return z3.Float32() if t == "f32" else z3.Float64()
        # fix and to_vec only change the static length constraint.
        sequence = t in ("vec", "array", "str", "bytes", "set", "dict")
        key = ("sequence", item_type(kind)) if sequence else kind
        if key in self.sorts:
            return self.sorts[key]
        self.visit()
        dt = z3.Datatype(f"Lamal{next(_ids)}")
        if sequence:
            items = z3.ArraySort(z3.IntSort(), self.sort(item_type(kind)))
            dt.declare("sequence", ("size", z3.IntSort()), ("data", items))
        elif t in ("opt", "res"):
            dt.declare("left", ("first", self.sort(kind.items[0])))
            if t == "res":
                dt.declare("right", ("second", self.sort(kind.items[1])))
            else:
                dt.declare("right")
        else:
            dt.declare("product", *((f"p{i}", self.sort(k)) for i, k in enumerate(kind.items)))
        self.sorts[key] = dt.create()
        return self.sorts[key]

    def empty_data(self, kind):
        return z3.FreshConst(z3.ArraySort(z3.IntSort(), self.sort(item_type(kind))))

    def literal(self, kind, items):
        a = self.empty_data(kind)
        for i, value in enumerate(items):
            self.visit()
            a = z3.Store(a, i, value)
        return self.sort(kind).sequence(len(items), a)

    def valid(self, kind, x):
        """Restrict all inputs, including nested elements and active payloads."""
        self.visit()
        t = tag(kind)
        if t in INTEGER_BOUNDS:
            return bounded(x, *INTEGER_BOUNDS[t])
        if t in FLOATS:
            return z3.And(finite(x), z3.Not(z3.And(z3.fpIsZero(x), z3.fpIsNegative(x))))
        if t == "range":
            return bounded(x, *kind.numbers)
        if t == "enum":
            return bounded(x, 0, len(kind.fields) - 1)
        if t == "bool":
            return z3.BoolVal(True)
        if t == "codepoint":
            return z3.Or(x == 9, x == 10, x == 13, bounded(x, 32, 0xd7ff),
                         bounded(x, 0xe000, 0x10ffff))
        if t in ("record", "pair", "tuple"):
            return z3.And(*(self.valid(k, field(x, i)) for i, k in enumerate(kind.items)))
        if t in ("opt", "res"):
            return z3.If(left(x), self.valid(kind.items[0], payload(x, 0)),
                         True if t == "opt" else self.valid(kind.items[1], payload(x, 1)))
        n = z3.IntVal(kind.numbers[0]) if t == "array" else size(x)
        length = size(x) == n if t == "array" else bounded(n, 0, MAX_INT)
        valid = indexed(n, lambda i: self.valid(item_type(kind), data(x)[i]))
        if t in KEYED:
            # Give the solver the finite domain bound directly. Inferring it
            # from the quantified uniqueness rule alone can require enumeration.
            key_type = kind.items[0]
            if key_type == "bool":
                length = z3.And(length, n <= 2)
            elif tag(key_type) == "enum":
                length = z3.And(length, n <= len(key_type.fields))
            elif tag(key_type) == "range":
                lo, hi = key_type.numbers
                length = z3.And(length, n <= hi - lo + 1)
            elif key_type == "u8":
                length = z3.And(length, n <= 256)

            def distinct(i):
                key = entry_key(kind, data(x)[i])
                return indexed(i, lambda j: z3.Not(self.equal(
                    kind.items[0], key, entry_key(kind, data(x)[j]))))
            # Small models need only a few direct comparisons. Retain the
            # quantified rule for the entire domain above this threshold.
            small = z3.And(*(z3.Implies(i < n, distinct(z3.IntVal(i))) for i in range(1, 4)))
            return z3.And(length, valid, z3.If(n <= 4, small, indexed(n, distinct)))
        return z3.And(length, valid)

    def equal(self, kind, x, y):
        self.visit()
        t = tag(kind)
        if x.eq(y):
            return z3.BoolVal(True)
        if t in INTEGER_BOUNDS or t in ("bool", "range", "enum", "codepoint"):
            return x == y
        if t in FLOATS:
            return z3.fpEQ(x, y)
        if t in ("pair", "record", "tuple"):
            return z3.And(*(self.equal(k, field(x, i), field(y, i))
                            for i, k in enumerate(kind.items)))
        if t in ("opt", "res"):
            a = self.equal(kind.items[0], payload(x, 0), payload(y, 0))
            b = True if t == "opt" else self.equal(kind.items[1], payload(x, 1), payload(y, 1))
            return z3.And(left(x) == left(y), z3.If(left(x), a, b))
        n = z3.IntVal(kind.numbers[0]) if t == "array" else size(x)
        # A literal on either side fixes the number of equality obligations.
        if z3.is_int_value(z3.simplify(size(y))):
            n = size(y)
        if t in KEYED:
            # With unique keys and equal cardinalities, inclusion suffices.
            def present(i):
                return z3.Not(indexed(n, lambda j: z3.Not(self.equal(
                    item_type(kind), data(x)[i], data(y)[j]))))
            return z3.And(size(x) == size(y), indexed(n, present))
        return z3.And(size(x) == size(y),
                      indexed(n, lambda i: self.equal(item_type(kind), data(x)[i], data(y)[i])))

    def decode(self, model, kind, x):
        """Recover canonical JSON values without materializing giant witnesses."""
        self.replay_budget -= 1
        if self.replay_budget < 0:
            raise Unproved("counterexample exceeds replay limit")

        def integer(term):
            v = model.eval(term, model_completion=True)
            if not z3.is_int_value(v):
                raise Unproved("incomplete integer model")
            return v.as_long()

        def boolean(term):
            v = model.eval(term, model_completion=True)
            if not (z3.is_true(v) or z3.is_false(v)):
                raise Unproved("incomplete Boolean model")
            return z3.is_true(v)

        t = tag(kind)
        if t == "enum":
            index = integer(x)
            if not 0 <= index < len(kind.fields):
                raise Unproved("invalid enum model")
            return kind.fields[index]
        if t in INTEGER_BOUNDS or t in ("range", "codepoint"):
            return integer(x)
        if t in FLOATS:
            if not boolean(finite(x)):
                raise Unproved("nonfinite floating-point model")
            bits = model.eval(z3.fpToIEEEBV(x), model_completion=True)
            if not z3.is_bv_value(bits):
                raise Unproved("incomplete floating-point model")
            width = 4 if t == "f32" else 8
            return struct.unpack(">f" if t == "f32" else ">d", bits.as_long().to_bytes(width, "big"))[0]
        if t == "bool":
            return boolean(x)
        if t in ("pair", "record", "tuple"):
            parts = [self.decode(model, k, field(x, i)) for i, k in enumerate(kind.items)]
            return dict(zip(kind.fields, parts, strict=True)) if t == "record" else parts
        if t in ("opt", "res"):
            side = int(not boolean(left(x)))
            if t == "opt" and side:
                return {"none": True}
            key = "some" if t == "opt" else ("ok", "err")[side]
            return {key: self.decode(model, kind.items[side], payload(x, side))}
        n = integer(size(x))
        if not 0 <= n <= self.replay_budget:
            raise Unproved("counterexample exceeds replay limit")
        items = [self.decode(model, item_type(kind), data(x)[i]) for i in range(n)]
        return "".join(map(chr, items)) if t == "str" else items
