"""Emit C11 labels and managed call frames for a verified graph of scalar functions."""
from ..diagnostics import Diagnostic, ROOT
from ..ir import Branch, Function, Jump, Return
from ..ir.verify import verify, require
from ..types import CALL_LIMIT


def string(text):
    # Octal escapes have a fixed maximum length and cannot form C trigraphs.
    return '"' + "".join(chr(b) if 32 <= b < 127 and b not in (34, 63, 92)
                         else f"\\{b:03o}" for b in text.encode("utf-8")) + '"'


def var(value):
    return f"frame->v[{value.id}]"


def failure(ins, code, name):
    origin = string(Diagnostic(code, ins.span).json())
    nested = string(Diagnostic(code, ins.span, fn=name).json())
    return f'return (Outcome){{0, "{code}", frame == stack ? {origin} : {nested}}};'


def instruction(ins, name):
    op = ins.op
    args = list(map(var, ins.args))
    if ins.result is None:
        yield f"if (!{args[0]}) " + failure(ins, ins.failures[0], name)
        return
    dst = var(ins.result)
    if op == "const":
        rhs = f"({int(ins.literal)}LL)"
    elif op == "not":
        rhs = "!" + args[0]
    else:
        x, y = args
        if "E_DIV_ZERO" in ins.failures:
            yield f"if ({y} == 0) " + failure(ins, "E_DIV_ZERO", name)
        if op in ("min", "max"):
            cmp = "<" if op == "min" else ">"
            rhs = f"{x} {cmp} {y} ? {x} : {y}"
        else:
            operator = {"div": "/", "mod": "%"}.get(op, op)
            rhs = f"{x} {operator} {y}"
    yield f"{dst} = {rhs};"
    if "E_OVERFLOW" in ins.failures:
        yield f"if ({dst} < INT32_MIN || {dst} > INT32_MAX) " + failure(ins, "E_OVERFLOW", name)


def kernel(functions, ids):
    # Each frame keeps its caller's live SSA values through the postcondition.
    # No generated function name or label contains user-controlled text.
    width = 1
    has_calls = False
    for fn in functions.values():
        for block in fn.blocks:
            for param in block.params:
                width = max(width, param.id + 1)
            for ins in block.instructions:
                has_calls |= ins.op == "call"
                if ins.result:
                    width = max(width, ins.result.id + 1)
    yield "#include <stdlib.h>"
    yield f"enum {{ DEPTH = {CALL_LIMIT if has_calls else 1} }};"
    yield f"typedef struct {{ size_t resume; int64_t v[{width}]; }} Frame;"
    yield "static Outcome dispatch(Frame *stack, size_t entry, const int64_t *args) {"
    yield "    Frame *frame = stack;"
    yield "    int64_t result;"
    yield "    (void)args;"
    yield "    switch (entry) {"
    for name, fn in functions.items():
        yield f"    case {ids[name]}:"
        for i, p in enumerate(fn.blocks[0].params):
            yield f"        {var(p)} = args[{i}];"
        yield f"        goto f{ids[name]}_b0;"
    yield "    default: abort();"
    yield "    }"

    sites = 0
    for name, fn in functions.items():
        prefix = f"f{ids[name]}_b"
        for index, block in enumerate(fn.blocks):
            yield f"{prefix}{index}:"
            for ins in block.instructions:
                if ins.op == "call":
                    # The IR has already sequenced every argument before this check.
                    yield "    if (frame == stack + DEPTH - 1) " + failure(ins, "E_CALL_DEPTH", name)
                    callee = functions[ins.callee]
                    for param, arg in zip(callee.blocks[0].params, ins.args, strict=True):
                        yield f"    frame[1].v[{param.id}] = {var(arg)};"
                    yield f"    frame->resume = {sites};"
                    yield "    ++frame;"
                    yield f"    goto f{ids[ins.callee]}_b0;"
                    yield f"resume{sites}:"
                    yield f"    {var(ins.result)} = result;"
                    sites += 1
                else:
                    for line in instruction(ins, name):
                        yield "    " + line
            match block.end:
                case Return(value):
                    yield f"    result = {var(value)};"
                    yield "    goto finish;"
                case Branch(cond, yes, no):
                    yield f"    if ({var(cond)}) goto {prefix}{yes}; else goto {prefix}{no};"
                case Jump(target, args):
                    for param, arg in zip(fn.blocks[target].params, args, strict=True):
                        yield f"    {var(param)} = {var(arg)};"
                    yield f"    goto {prefix}{target};"
    yield "finish:"
    yield "    if (frame == stack) return (Outcome){result, NULL, NULL};"
    yield "    --frame;"
    yield "    switch (frame->resume) {"
    for index in range(sites):
        yield f"    case {index}: goto resume{index};"
    yield "    default: abort();"
    yield "    }"
    yield "}"
    yield "static Outcome compute(size_t entry, const int64_t *args) {"
    yield "    Frame *stack = calloc(DEPTH, sizeof(Frame));"
    resource = string(Diagnostic("E_RESOURCE").json())
    yield f'    if (!stack) return (Outcome){{0, "E_RESOURCE", {resource}}};'
    yield "    Outcome answer = dispatch(stack, entry, args);"
    yield "    free(stack);"
    yield "    return answer;"
    yield "}"


def main(fn, entry):
    sig = "".join(t[0] for t in fn.inputs)
    yield "int main(void) {"
    yield f"    int64_t args[{max(1, len(sig))}] = {{0}};"
    yield "    size_t bad = SIZE_MAX;"
    yield f'    if (!read_args(args, "{sig}", &bad)) return input_failure(bad);'
    yield f"    Outcome answer = compute({entry}, args);"
    yield r'    if (answer.code) { fprintf(stderr, "%s\n", answer.diagnostic);'
    yield r'        return strcmp(answer.code, "E_RESOURCE") ? 3 : 70; }'
    yield f'    print_value(stdout, answer.value, {int(fn.output == "bool")});'
    yield r"    putchar('\n');"
    yield "    return 0;"
    yield "}"


def test_main(functions, ids, tests):
    yield "int main(void) {"
    yield "    Outcome got;"
    for i, (name, test) in enumerate(tests):
        boolean = int(functions[name].output == "bool")
        args = ", ".join(f"{int(a)}LL" for a in test.args) or "0"
        expected = test.expected
        if isinstance(expected, str):
            literal = f'0, "{expected}", NULL'
        else:
            literal = f"{int(expected)}LL, NULL, NULL"
        prefix = string(Diagnostic("E_TEST", test.span, fn=name).json()[:-1])
        yield f"    got = compute({ids[name]}, (int64_t[]){{{args}}});"
        yield r'    if (got.code && !strcmp(got.code, "E_RESOURCE")) {'
        yield r'        fprintf(stderr, "%s\n", got.diagnostic); return 70; }'
        yield f"    if (!matches(got, (Outcome){{{literal}}}, {boolean}, {prefix})) {{"
        yield f'        puts("{{\\"passed\\":{i},\\"failed\\":1}}");'
        yield "        return 2;"
        yield "    }"
    yield f'    puts("{{\\"passed\\":{len(tests)},\\"failed\\":0}}");'
    yield "    return 0;"
    yield "}"


def emit_graph(functions, entry=None, tests=None):
    signatures = {name: fn.signature for name, fn in functions.items()}
    for name, fn in functions.items():
        require(fn.name == name, "inconsistent link name")
        verify(fn, signatures)
    ids = {name: i for i, name in enumerate(functions)}
    runtime = (ROOT / "runtime/scalar.h").read_text(encoding="utf-8")
    wrapper = (main(functions[entry], ids[entry]) if tests is None
               else test_main(functions, ids, tests))
    return "\n".join([f"#define P_TEST {int(tests is not None)}", runtime,
                      *kernel(functions, ids), *wrapper, ""])


def emit(fn: Function, tests=None):
    cases = None if tests is None else [(fn.name, test) for test in tests]
    return emit_graph({fn.name: fn}, fn.name, cases)
