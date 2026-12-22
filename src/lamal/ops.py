"""Operator roles shared by parsing, type checking and IR verification."""
import re

from .floating import FORMATS

MIN_INT, MAX_INT = -(2**31), 2**31 - 1
INTEGER_BOUNDS = {
    "int": (MIN_INT, MAX_INT),
    "i64": (-(2**63), 2**63 - 1),
    "u8": (0, 255),
    "u32": (0, 2**32 - 1),
    "u64": (0, 2**64 - 1),
}
INTEGERS = frozenset(INTEGER_BOUNDS)
FLOATS = frozenset(FORMATS)
NUMBERS = INTEGERS | FLOATS
SCALARS = NUMBERS | {"bool", "range", "enum"}
KEYED = {"dict", "set"}
FIXED_ITEMS = {"str": "str", "bytes": "u8"}

UNARY = set("not wide first second some len to_vec sum sort bytes".split()) | NUMBERS
BINARY = set("+ - * div mod min max < <= > >= == != and or pair at push concat zip has lookup insert remove".split())
ARITHMETIC = {"+", "-", "*", "div", "mod", "min", "max"}
ORDER = {"<", "<=", ">", ">="}
EQUALITY = {"==", "!="}
LOGICAL = {"not", "and", "or"}
KEYWORDS = (UNARY | BINARY | set("""
    use type fn in let assert return out test fails result int bool str range array
    vec opt res if true false field bound fit fix none ok err match map filter find
    fold repeat enum tuple dict set nth put
""".split()))
TYPE_FORMS = {
    **dict.fromkeys(NUMBERS, ""), "bool": "", "str": "", "bytes": "", "range": "nn", "array": "nt",
    "vec": "t", "opt": "t", "pair": "tt", "res": "tt", "set": "t", "dict": "tt",
}
# e expression, t type, n integer token, v name, f function reference
FORMS = {
    **dict.fromkeys(UNARY, "e"), **dict.fromkeys(BINARY, "ee"),
    "if": "eee", "field": "ve", "nth": "ne", "put": "eee",
    "bound": "nnn", "fit": "nne", "fix": "ne",
    "none": "t", "ok": "tte", "err": "tte",
    "map": "fe", "filter": "fe", "find": "fe", "fold": "fee", "repeat": "fee",
}
HIGHER = {"map", "filter", "fold", "find", "repeat"}
SEQUENCES = {"array", "vec"}


def valid_hex(value):
    return (isinstance(value, str) and len(value) % 2 == 0 and len(value) <= 2 * MAX_INT
            and re.fullmatch("[0-9a-f]*", value) is not None)


def valid_string(value):
    return (isinstance(value, str) and len(value) <= MAX_INT and
            all((ord(c) >= 32 or c in "\n\r\t") and not 0xd800 <= ord(c) <= 0xdfff for c in value))
