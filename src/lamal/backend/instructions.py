"""Emit operations for verified SSA. Normal instructions initialize a fresh slot."""
from ..diagnostics import Diagnostic
from ..ops import ARITHMETIC, ORDER, EQUALITY, FLOATS, INTEGER_BOUNDS, SCALARS
from ..types import tag


def string(text):
    # Octal escapes have a fixed maximum length and cannot form C trigraphs.
    return '"' + "".join(chr(b) if 32 <= b < 127 and b not in (34, 63, 92)
                         else f"\\{b:03o}" for b in text.encode("utf-8")) + '"'


def var(value):
    return f"frame->v[{value.id}]"


def local(value):
    return f"v{value.id}"


def leaf_failure(ins, code, name):
    nested = string(Diagnostic(code, ins.span, fn=name).json())
    return f'return (Outcome){{scalar(0), "{code}", {nested}}};'


def failure(ins, code, name):
    origin = string(Diagnostic(code, ins.span).json())
    nested = string(Diagnostic(code, ins.span, fn=name).json())
    return f'return unwind(stack, frame, "{code}", frame == stack ? {origin} : {nested});'


INTEGER_C = {"int": "int32_t", "i64": "int64_t", "u8": "uint8_t",
             "u32": "uint32_t", "u64": "uint64_t"}


def unsigned(kind):
    return kind in INTEGER_C and INTEGER_C[kind].startswith("u")


def number(slot, kind):
    if kind in FLOATS:
        return slot + ".f"
    return slot + (".u" if unsigned(kind) else ".n")


def scalar(kind, expression):
    if kind in FLOATS:
        return f"real_scalar({expression})"
    constructor = "unsigned_scalar" if unsigned(kind) else "scalar"
    return f"{constructor}({expression})"


def real_result(ins, name, dst, expression, fail):
    # Force one rounding per AST node, including at a multiply/add boundary.
    ctype = "float" if ins.result.kind == "f32" else "double"
    yield "{"
    yield f"    volatile {ctype} tmp = {expression};"
    yield "    if (!isfinite(tmp)) " + fail(ins, "E_OVERFLOW", name)
    yield f"    {dst} = real_scalar(tmp);"
    yield "}"


def arithmetic(ins, name, args, dst, fail):
    op, kind = ins.op, ins.args[0].kind
    a, b = (number(v, kind) for v in args)
    if kind in FLOATS and op in ("+", "-", "*", "div"):
        if op == "div":
            yield f"if ({b} == 0) " + fail(ins, "E_DIV_ZERO", name)
            op = "/"
        if kind == "f32":
            a, b = f"(float){a}", f"(float){b}"
        yield from real_result(ins, name, dst, f"{a} {op} {b}", fail)
        return
    if op in ("+", "-", "*"):
        # GCC checks the exact mathematical result against the destination
        # width before narrowing, including products of two uint64_t values.
        builtin = {"+": "add", "-": "sub", "*": "mul"}[op]
        yield "{"
        yield f"    {INTEGER_C[kind]} tmp;"
        yield f"    if (__builtin_{builtin}_overflow({a}, {b}, &tmp)) " + fail(ins, "E_OVERFLOW", name)
        yield f"    {dst} = {scalar(kind, 'tmp')};"
        yield "}"
        return
    if op in ("div", "mod"):
        yield f"if (!{b}) " + fail(ins, "E_DIV_ZERO", name)
        operator = "/" if op == "div" else "%"
        value = f"{a} {operator} {b}"
        if not unsigned(kind):
            minimum = "INT64_MIN" if kind == "i64" else "INT32_MIN"
            exceptional = f"{a} == {minimum} && {b} == -1"
            if op == "div":
                yield f"if ({exceptional}) " + fail(ins, "E_OVERFLOW", name)
            elif kind == "i64":
                value = f"({exceptional}) ? 0 : {value}"
    elif op in ("min", "max"):
        cmp = "<" if op == "min" else ">"
        value = f"{a} {cmp} {b} ? {a} : {b}"
    else:
        value = f"{a} {op} {b}"
    yield f"{dst} = {scalar(ins.result.kind, value)};"


def instruction(ins, name, types, *, slot=var, fail=failure):
    op = ins.op
    args = list(map(slot, ins.args))
    if ins.result is None:
        yield f"if (!{args[0]}.n) " + fail(ins, ins.failures[0], name)
        return
    dst, kind = slot(ins.result), ins.result.kind
    t = types[kind]
    x = args[0] if args else None
    if op == "const":
        if kind == "str":
            s = ins.literal
            rhs = (f"text_value({t}, (const unsigned char *){string(s)}, "
                   f"{len(s.encode('utf-8'))}, {len(s)})")
        elif kind == "bytes":
            raw = bytes.fromhex(ins.literal)
            data = "".join(f"\\{b:03o}" for b in raw)
            rhs = f'byte_value({t}, "{data}", {len(raw)})'
        elif kind in FLOATS:
            rhs = f"real_scalar({ins.literal.hex()})"
        elif tag(kind) == "enum":
            rhs = f"scalar({kind.fields.index(ins.literal)})"
        elif unsigned(kind):
            rhs = f"unsigned_scalar({ins.literal}ULL)"
        elif ins.literal == -(2**63):
            rhs = "scalar(INT64_MIN)"
        else:
            rhs = f"scalar({int(ins.literal)}LL)"
    elif op in EQUALITY:
        source = ins.args[0].kind
        if tag(source) in SCALARS:
            rhs = f"scalar({number(x, source)} {op} {number(args[1], source)})"
        else:
            rhs = f"scalar({'!' if op == '!=' else ''}equal({x}, {args[1]}))"
    elif op in ("not", "is_left"):
        rhs = f"scalar(!{x}.n)"
    elif op in ARITHMETIC | ORDER:
        yield from arithmetic(ins, name, args, dst, fail)
        return
    elif op == "cast":
        source = ins.args[0].kind
        value = number(x, source)
        if kind in FLOATS:
            yield from real_result(ins, name, dst, value, fail)
            return
        lo, hi = INTEGER_BOUNDS[kind]
        if source in FLOATS:
            # C truncates toward zero. At -2^63 the preceding double is
            # already below the integer range, so use a strict lower test.
            lower = f"< {lo}.0" if kind == "i64" else f"<= {lo - 1}.0"
            yield f"if ({value} {lower} || {value} >= {hi + 1}.0) " + fail(ins, "E_OVERFLOW", name)
        else:
            a, b = INTEGER_BOUNDS[source]
            if a < lo:
                yield f"if ({value} < {lo}LL) " + fail(ins, "E_OVERFLOW", name)
            if b > hi:
                yield f"if ({value} > {hi}LL) " + fail(ins, "E_OVERFLOW", name)
        rhs = scalar(kind, value)
    elif op == "wide":
        rhs = x
    elif op in ("record", "pair", "tuple", "array", "vec", "dict", "set"):
        yield f"{dst} = sequence({t}, {len(args)});"
        yield f"if (!{dst}.obj) goto resource;"
        if op in ("dict", "set"):
            yield f"{dst}.obj->len = 0;"
            for v in args:
                yield f"add_entry({dst}.obj, {v});"
            return
        for i, v in enumerate(args):
            yield f"put_item({dst}.obj, {i}, retain({v}));"
        return
    elif op in ("some", "none", "ok", "err"):
        payload = "&" + x if x else "NULL"
        rhs = f"variant({t}, {int(op in ('none', 'err'))}, {payload})"
    elif op in ("project", "payload"):
        index = ins.literal if op == "project" else 0
        yield f"{dst} = retain({x}.obj->items[{index}]);"
        return
    elif op == "fit":
        lo, hi = kind.items[0].numbers
        rhs = (f"({lo}LL <= {x}.n && {x}.n <= {hi}LL) ? "
               f"variant({t}, 0, &{x}) : variant({t}, 1, NULL)")
    elif op == "fix":
        array = kind.items[0]
        yield f"if ({x}.obj->len == {array.numbers[0]}) {{"
        yield f"    Value a = copy_sequence({types[array]}, {x}.obj);"
        yield "    if (!a.obj) goto resource;"
        yield f"    {dst} = variant({t}, 0, &a);"
        yield "    release(a);"
        yield f"}} else {dst} = variant({t}, 1, NULL);"
        yield f"if (!{dst}.obj) goto resource;"
        return
    elif op == "len":
        rhs = f"scalar({x}.obj->len)"
    elif op == "at":
        rhs = f"at_index({t}, {x}, {args[1]}.n)"
    elif op in ("has", "lookup", "put", "insert", "remove"):
        arg = args[1]
        key = f"{arg}.obj->items[0]" if op == "put" else arg
        yield "{"
        yield f"    size_t i = position({x}.obj, {key});"
        if op == "has":
            yield f"    {dst} = scalar(i < {x}.obj->len);"
        elif op == "lookup":
            yield f"    {dst} = i < {x}.obj->len ? variant({t}, 0, &{x}.obj->items[i].obj->items[1])"
            yield f"                              : variant({t}, 1, NULL);"
        else:
            if op != "remove":
                yield f"    if (i == INT32_MAX) " + fail(ins, "E_SIZE", name)
            entry = "NULL" if op == "remove" else "&" + arg
            yield f"    {dst} = change_entry({x}, i, {entry});"
        if op != "has":
            yield f"    if (!{dst}.obj) goto resource;"
        yield "}"
        return
    elif op in ("push", "concat"):
        extra = "1" if op == "push" else args[1] + ".obj->len"
        yield f"if ({x}.obj->len > INT32_MAX - {extra}) " + fail(ins, "E_SIZE", name)
        rhs = f"combine({t}, {x}, {args[1]}, {int(op == 'push')})"
    elif op == "zip":
        rhs = f"zip_values({t}, {types[kind.items[0]]}, {x}, {args[1]})"
    elif op == "sum":
        yield f"if (!checked_sum({x}.obj, K_{kind.upper()}, &{dst})) " + fail(ins, "E_OVERFLOW", name)
        return
    elif op in ("to_vec", "to_bytes", "sort"):
        rhs = f"copy_sequence({t}, {x}.obj)"
    else:
        raise ValueError(f"unknown instruction {op}")
    yield f"{dst} = {rhs};"
    if tag(kind) not in SCALARS:
        yield f"if (!{dst}.obj) goto resource;"
    if op == "sort":
        yield f"if (!sort_numbers({dst}.obj, K_{kind.items[0].upper()})) goto resource;"


def invoke(ins, name, site, target, params, args, direct):
    # All arguments have already been evaluated. The callee borrows from the
    # caller only long enough to acquire a separate reference for each slot.
    if direct:
        # A leaf cannot make another call. Check its logical frame before entry.
        yield "if (frame - stack == CALL_LIMIT - 1) " + failure(ins, "E_CALL_DEPTH", name)
        yield "{"
        yield f"    Outcome leaf = leaf{target}({', '.join(args)});"
        yield "    if (leaf.code) return unwind(stack, frame, leaf.code, leaf.diagnostic);"
        yield "    result = leaf.value;"
        yield "}"
        return
    yield "if (frame == stack + DEPTH - 1) " + failure(ins, "E_CALL_DEPTH", name)
    for param, arg in zip(params, args, strict=True):
        yield f"frame[1].v[{param.id}] = retain({arg});"
    yield f"frame->resume = {site};"
    yield "++frame;"
    yield f"goto f{target}_b0;"
    yield f"resume{site}:"


def call(ins, name, types, site, target, params, direct):
    """Specialize iteration at its call site, keeping state across recursive calls."""
    dst = var(ins.result)
    op, args = ins.op, list(map(var, ins.args))
    if op == "call":
        yield from invoke(ins, name, site, target, params, args, direct)
        yield f"{dst} = result;"
        return

    # Scalar accumulators need no ownership transfers. Keep both the counter
    # and accumulator local across direct calls so GCC can use registers.
    if direct and op in ("repeat", "fold"):
        if op == "repeat":
            yield f"if ({args[0]}.n < 0) " + failure(ins, "E_COUNT", name)
            start, limit, inputs = args[1], f"(size_t){args[0]}.n", ["acc"]
        else:
            start, limit = args[0], args[1] + ".obj->len"
            inputs = ["acc", f"item_at({args[1]}.obj, i)"]
        yield "{"
        yield f"    Value acc = {start};"
        yield f"    for (size_t i = 0; i < {limit}; ++i) {{"
        yield from invoke(ins, name, site, target, params, inputs, direct)
        yield "        acc = result;"
        yield "    }"
        yield f"    {dst} = acc;"
        yield "}"
        return

    t = types[ins.result.kind]
    index = "frame->index"
    if op == "repeat":
        yield f"if ({args[0]}.n < 0) " + failure(ins, "E_COUNT", name)
        yield f"{dst} = retain({args[1]});"
        limit = f"(size_t){args[0]}.n"
        inputs = [dst]
    else:
        xs = args[-1] + ".obj"
        limit, item = xs + "->len", f"item_at({xs}, {index})"
        inputs = [dst, item] if op == "fold" else [item]
        if op == "fold":
            yield f"{dst} = retain({args[0]});"
        elif op in ("map", "filter"):
            yield f"{dst} = sequence({t}, {limit});"
            yield f"if (!{dst}.obj) goto resource;"
            if op == "filter":
                yield f"{dst}.obj->len = 0;"
    yield f"{index} = 0;"
    yield f"loop{site}:"
    yield f"if ({index} >= {limit}) goto done{site};"
    yield from invoke(ins, name, site, target, params, inputs, direct)
    if op == "map":
        yield f"put_item({dst}.obj, {index}, result);"
    elif op == "filter":
        yield f"if (result.n) put_item({dst}.obj, {dst}.obj->len++, retain({item}));"
    elif op == "find":
        yield f"if (result.n) goto done{site};"
    else:
        yield f"move_to(&{dst}, result);"
    yield f"++{index};"
    yield f"goto loop{site};"
    yield f"done{site}: ;"
    if op == "find":
        yield f"if ({index} < {limit}) {{"
        yield f"    Value found = {item};"
        yield f"    {dst} = variant({t}, 0, &found);"
        yield f"}} else {dst} = variant({t}, 1, NULL);"
        yield f"if (!{dst}.obj) goto resource;"
