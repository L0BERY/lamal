"""Shape and callback checks independent of the source type checker."""
from functools import lru_cache

from ..types import Compound, entry_type, tag
from ..ops import FIXED_ITEMS, HIGHER, KEYED, NUMBERS, SEQUENCES, MIN_INT, MAX_INT


@lru_cache(maxsize=2048)
def valid(kind):
    pending = [kind]
    seen = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        if not valid_node(current):
            return False
        seen.add(id(current))
        if isinstance(current, Compound):
            pending.extend(current.items)
    return True


def valid_node(kind):
    if not isinstance(kind, Compound):
        return kind in NUMBERS or kind in ("bool", "str", "bytes")
    k, args, bounds = kind.tag, kind.items, kind.numbers
    if k == "enum":
        return (bool(kind.name) and not bounds and not args and bool(kind.fields)
                and all(isinstance(n, str) and n for n in kind.fields)
                and len(kind.fields) == len(set(kind.fields)))
    if k == "record":
        return (bool(kind.name) and not bounds and bool(args) and
                len(args) == len(kind.fields) == len(set(kind.fields)))
    if kind.fields or kind.name:
        return False
    if k == "range":
        return not args and len(bounds) == 2 and MIN_INT <= bounds[0] <= bounds[1] <= MAX_INT
    if k == "array":
        return len(args) == len(bounds) == 1 and 0 <= bounds[0] <= MAX_INT
    if k == "tuple":
        return not bounds and len(args) >= 2
    return not bounds and len(args) == {"opt": 1, "vec": 1, "pair": 2, "res": 2,
                                        "set": 1, "dict": 2}.get(k)


def callback(op, args, target, signature):
    params, out = signature
    if op == "repeat":
        return args == ("int", target) and params == (target,) and out == target
    if len(args) != (2 if op == "fold" else 1) or tag(args[-1]) not in SEQUENCES:
        return False
    seq = args[-1]
    item = seq.items[0]
    if op == "fold":
        return params == (target, item) and args[0] == out == target
    if params != (item,):
        return False
    if op == "map":
        return target == Compound(seq.tag, (out,), seq.numbers)
    return out == "bool" and target == Compound("opt" if op == "find" else "vec", (item,))


def compatible(ins, args, target, signatures):
    op, index = ins.op, ins.literal
    if not valid(target):
        return False
    if op in HIGHER:
        return callback(op, args, target, signatures[ins.callee])
    if op in ("record", "pair", "tuple"):
        return tag(target) == op and args == target.items
    if op in KEYED:
        return tag(target) == op and all(t == entry_type(target) for t in args)
    if op in ("array", "vec"):
        return (tag(target) == op and (op == "vec" or len(args) == target.numbers[0])
                and all(t == target.items[0] for t in args))
    if op in ("ok", "err", "some", "none"):
        expected = "res" if op in ("ok", "err") else "opt"
        return tag(target) == expected and args == (() if op == "none" else (target.items[int(op == "err")],))
    if op in ("has", "lookup", "insert", "put", "remove"):
        if len(args) != 2 or tag(args[0]) not in KEYED:
            return False
        x, y = args
        if op == "put":
            return x.tag == "dict" and y == entry_type(x) and target == x
        if y != x.items[0]:
            return False
        if op == "has":
            return target == "bool"
        if op == "lookup":
            return x.tag == "dict" and target == Compound("opt", (x.items[1],))
        return (op == "remove" or x.tag == "set") and target == x
    if len(args) != (2 if op in ("at", "push", "concat", "zip") else 1):
        return False
    x = args[0]
    if op in ("project", "payload"):
        allowed = {"pair", "record", "tuple"} if op == "project" else {"opt", "res"}
        return (tag(x) in allowed and type(index) is int and
                0 <= index < len(x.items) and x.items[index] == target)
    if op == "is_left":
        return tag(x) in ("opt", "res") and target == "bool"
    if op == "wide":
        return tag(x) == "range" and target == "int"
    if op == "cast":
        return x in NUMBERS and target in NUMBERS
    if op == "fit":
        return x == "int" and tag(target) == "opt" and tag(target.items[0]) == "range"
    if tag(x) in KEYED:
        return ((op == "len" and target == "int") or
                (op == "to_vec" and target == Compound("vec", (entry_type(x),))))
    if tag(x) not in SEQUENCES and x not in FIXED_ITEMS:
        return False
    item = FIXED_ITEMS[x] if x in FIXED_ITEMS else x.items[0]
    if op == "len":
        return target == "int"
    if op == "at":
        return args[1] == "int" and target == Compound("opt", (item,))
    if op == "concat":
        return tag(x) in ("str", "bytes", "vec") and x == args[1] == target
    if op == "push":
        return tag(x) in ("vec", "bytes") and args[1] == item and x == target
    if op == "to_vec":
        return tag(x) in ("array", "bytes") and target == Compound("vec", (item,))
    if tag(x) not in SEQUENCES:
        return False
    if op == "to_bytes":
        return item == "u8" and target == "bytes"
    if op == "sum":
        return item == target and item in NUMBERS
    if op == "sort":
        return item in NUMBERS and target == x
    if op == "fix":
        return (x.tag == "vec" and tag(target) == "opt" and tag(target.items[0]) == "array"
                and target.items[0].items == x.items)
    if op == "zip":
        return (tag(args[1]) in SEQUENCES and
                target == Compound("vec", (Compound("pair", (item, args[1].items[0])),)))
    return False
