"""Finite binary32 and binary64 values, with one ties-to-even rounding step."""
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import math
import operator


# Precision (including the implicit bit), minimum and maximum normal exponent.
FORMATS = {"f32": (24, -126, 127), "f64": (53, -1022, 1023)}
OPERATIONS = {"+": operator.add, "-": operator.sub, "*": operator.mul, "div": operator.truediv}


def rounded(kind, value):
    """Round a rational directly to the target grid, including subnormals."""
    precision, emin, emax = FORMATS[kind]
    n, d = value.as_integer_ratio()
    if not n:
        return 0.0
    sign = -1 if n < 0 else 1
    n = abs(n)
    exponent = n.bit_length() - d.bit_length()
    if n << max(-exponent, 0) < d << max(exponent, 0):
        exponent -= 1
    if exponent > emax:
        raise OverflowError
    step = max(emin, exponent) - precision + 1
    divisor = d << max(step, 0)
    q, remainder = divmod(n << max(-step, 0), divisor)
    if 2 * remainder > divisor or (2 * remainder == divisor and q % 2):
        q += 1
    if q == 1 << precision and exponent == emax:
        raise OverflowError
    return math.ldexp(sign * q, step)


def literal(kind, text):
    # Bound exponents before constructing powers of ten for as_integer_ratio.
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise OverflowError from None
    if not value or value.adjusted() < -324:
        return 0.0
    if value.adjusted() > 308:
        raise OverflowError
    return rounded(kind, value)


def arithmetic(kind, op, x, y):
    return rounded(kind, OPERATIONS[op](Fraction(x), Fraction(y)))


def valid(kind, value):
    if type(value) is not float or not math.isfinite(value):
        return False
    try:
        return value == rounded(kind, value) and (value != 0 or math.copysign(1, value) > 0)
    except OverflowError:
        return False
