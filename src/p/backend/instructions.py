"""Emit operations for verified SSA. Normal instructions initialize a fresh slot."""
from ..diagnostics import Diagnostic
from ..ops import ARITHMETIC, ORDER, EQUALITY
from ..types import tag


def string(text):
    # Octal escapes have a fixed maximum length and cannot form C trigraphs.
    return '"' + "".join(chr(b) if 32 <= b < 127 and b not in (34, 63, 92)
                         else f"\\{b:03o}" for b in text.encode("utf-8")) + '"'


def var(value):
    return f"frame->v[{value.id}]"


def failure(ins, code, name):
    origin = string(Diagnostic(code, ins.span).json())
    nested = string(Diagnostic(code, ins.span, fn=name).json())
    return f'return unwind(stack, frame, "{code}", frame == stack ? {origin} : {nested});'


def instruction(ins, name, types):
    op = ins.op
    args = list(map(var, ins.args))
    if ins.result is None:
        yield f"if (!{args[0]}.n) " + failure(ins, ins.failures[0], name)
        return
    dst, kind = var(ins.result), ins.result.kind
    t = types[kind]
    x = args[0] if args else None
    if op == "const":
        if kind == "str":
            s = ins.literal
            rhs = (f"text_value({t}, (const unsigned char *){string(s)}, "
                   f"{len(s.encode('utf-8'))}, {len(s)})")
        else:
            rhs = f"scalar({int(ins.literal)}LL)"
    elif op in EQUALITY:
        rhs = f"scalar({'!' if op == '!=' else ''}equal({x}, {args[1]}))"
    elif op in ("not", "is_left"):
        rhs = f"scalar(!{x}.n)"
    elif op in ARITHMETIC | ORDER:
        # Even the product of two int32 values is representable in int64.
        a, b = [v + ".n" for v in args]
        if "E_DIV_ZERO" in ins.failures:
            yield f"if (!{b}) " + failure(ins, "E_DIV_ZERO", name)
        if op in ("min", "max"):
            cmp = "<" if op == "min" else ">"
            rhs = f"scalar({a} {cmp} {b} ? {a} : {b})"
        else:
            operator = {"div": "/", "mod": "%"}.get(op, op)
            rhs = f"scalar({a} {operator} {b})"
    elif op == "wide":
        rhs = x
    elif op in ("record", "pair", "array", "vec"):
        yield f"{dst} = sequence({t}, {len(args)});"
        yield f"if (!{dst}.obj) goto resource;"
        for i, v in enumerate(args):
            yield f"{dst}.obj->items[{i}] = retain({v});"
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
        yield f"    Value a = group({types[array]}, {x}.obj->len, {x}.obj->items);"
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
    elif op in ("push", "concat"):
        extra = "1" if op == "push" else args[1] + ".obj->len"
        yield f"if ({x}.obj->len > INT32_MAX - {extra}) " + failure(ins, "E_SIZE", name)
        rhs = f"combine({t}, {x}, {args[1]}, {int(op == 'push')})"
    elif op == "zip":
        rhs = f"zip_values({t}, {types[kind.items[0]]}, {x}, {args[1]})"
    elif op == "sum":
        yield f"for (size_t i = 0; i < {x}.obj->len; ++i) {{"
        yield f"    {dst}.n += {x}.obj->items[i].n;"
        yield f"    if ({dst}.n < INT32_MIN || {dst}.n > INT32_MAX) " + failure(ins, "E_OVERFLOW", name)
        yield "}"
        return
    elif op in ("to_vec", "sort"):
        rhs = f"group({t}, {x}.obj->len, {x}.obj->items)"
    else:
        raise ValueError(f"unknown instruction {op}")
    yield f"{dst} = {rhs};"
    if tag(kind) not in ("int", "bool", "range"):
        yield f"if (!{dst}.obj) goto resource;"
    if op == "sort":
        yield f"if ({dst}.obj->len > 1) qsort({dst}.obj->items, {dst}.obj->len, sizeof(Value), ascending);"
    if "E_OVERFLOW" in ins.failures:
        yield f"if ({dst}.n < INT32_MIN || {dst}.n > INT32_MAX) " + failure(ins, "E_OVERFLOW", name)


def invoke(ins, name, site, target, params, args):
    # All arguments have already been evaluated. The callee borrows from the
    # caller only long enough to acquire a separate reference for each slot.
    yield "if (frame == stack + DEPTH - 1) " + failure(ins, "E_CALL_DEPTH", name)
    for param, arg in zip(params, args, strict=True):
        yield f"frame[1].v[{param.id}] = retain({arg});"
    yield f"frame->resume = {site};"
    yield "++frame;"
    yield f"goto f{target}_b0;"
    yield f"resume{site}:"


def call(ins, name, types, site, target, params):
    """Specialize iteration at its call site, keeping state across recursive calls."""
    dst = var(ins.result)
    op, args = ins.op, list(map(var, ins.args))
    if op == "call":
        yield from invoke(ins, name, site, target, params, args)
        yield f"{dst} = result;"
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
        limit, item = xs + "->len", f"{xs}->items[{index}]"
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
    yield from invoke(ins, name, site, target, params, inputs)
    if op == "map":
        yield f"{dst}.obj->items[{index}] = result;"
    elif op == "filter":
        yield f"if (result.n) {dst}.obj->items[{dst}.obj->len++] = retain({item});"
    elif op == "find":
        yield f"if (result.n) goto done{site};"
    else:
        yield f"move_to(&{dst}, result);"
    yield f"++{index};"
    yield f"goto loop{site};"
    yield f"done{site}: ;"
    if op == "find":
        yield f"{dst} = {index} < {limit} ? variant({t}, 0, &{item}) : variant({t}, 1, NULL);"
        yield f"if (!{dst}.obj) goto resource;"
