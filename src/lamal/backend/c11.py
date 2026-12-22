"""Emit standalone C11 for a verified graph with an explicit bounded call stack."""
import json

from .loops import fused, pipelines, use_counts
from .instructions import call, instruction, leaf_failure, local, string, var
from ..diagnostics import Diagnostic, ROOT
from ..ir import Branch, Function, Jump, Return
from ..ir.verify import verify, require
from ..ops import SCALARS
from ..types import CALL_LIMIT, Compound, entry_type, tag


def layout(functions):
    types = {"str": 0}
    width = 1

    def add(kind):
        pending = [kind]
        while pending:
            item = pending.pop()
            if item not in types:
                types[item] = len(types)
                if item == "bytes":
                    pending.append("u8")
                if tag(item) == "dict":
                    pending.append(entry_type(item))
                elif isinstance(item, Compound):
                    pending.extend(reversed(item.items))

    for fn in functions.values():
        add(fn.output)
        for block in fn.blocks:
            for v in (*block.params, *(i.result for i in block.instructions if i.result)):
                width = max(width, v.id + 1)
                add(v.kind)
    return types, width


def descriptors(types):
    yield f'enum {{ P_STRING = {types["str"]} }};'
    yield "static const Type types[] = {"
    for t in types:
        fields = [f".kind=K_{tag(t).upper()}"]
        if tag(t) in ("record", "tuple", "enum"):
            fields.append(f".count={len(t.fields) or len(t.items)}")
            if t.fields:
                keys = ", ".join(map(string, t.fields))
                fields.append(f".names=(const char *const[]){{{keys}}}")
            if t.items:
                ids = ", ".join(str(types[k]) for k in t.items)
                fields.append(f".fields=(const int[]){{{ids}}}")
        elif tag(t) == "dict":
            fields.append(f".a={types[entry_type(t)]}")
        elif t == "bytes":
            fields.append(f".a={types['u8']}")
        elif tag(t) == "range":
            fields.extend([f".lo={t.numbers[0]}LL", f".hi={t.numbers[1]}LL"])
        elif isinstance(t, Compound):
            fields.extend(f".{key}={types[k]}" for key, k in zip("ab", t.items))
            if t.tag == "array":
                fields.append(f".count={t.numbers[0]}")
        yield "    {" + ", ".join(fields) + "},"
    yield "};"


def scalar_leaf(fn):
    """Bound code growth and keep ownership and nested calls on the managed path."""
    if len(fn.blocks) > 16 or sum(len(b.instructions) for b in fn.blocks) > 64:
        return False
    for block in fn.blocks:
        if any(tag(p.kind) not in SCALARS for p in block.params):
            return False
        for ins in block.instructions:
            if ins.callee or (ins.result and tag(ins.result.kind) not in SCALARS):
                return False
    return True


def leaf(fn, index, types):
    """Emit a direct C call for scalar leaves, sharing the checked instruction emitter."""
    args = ", ".join(f"Value {local(p)}" for p in fn.blocks[0].params)
    yield f"static inline Outcome leaf{index}({args or 'void'}) {{"
    for i, block in enumerate(fn.blocks):
        if i:
            for param in block.params:
                yield f"    Value {local(param)};"
        for ins in block.instructions:
            if ins.result:
                yield f"    Value {local(ins.result)};"
    for i, block in enumerate(fn.blocks):
        if i:
            yield f"b{i}:"
        for ins in block.instructions:
            for line in instruction(ins, fn.name, types, slot=local, fail=leaf_failure):
                yield "    " + line
        match block.end:
            case Return(value):
                yield f"    return (Outcome){{{local(value)}, NULL, NULL}};"
            case Branch(cond, yes, no):
                yield f"    if ({local(cond)}.n) goto b{yes}; else goto b{no};"
            case Jump(target, args):
                for param, arg in zip(fn.blocks[target].params, args, strict=True):
                    yield f"    {local(param)} = {local(arg)};"
                yield f"    goto b{target};"
    yield "}"


def kernel(functions, ids, types, width, fast):
    # Frames own each initialized SSA slot until return or a failure exit.
    targets = {ins.callee for fn in functions.values() for block in fn.blocks
               for ins in block.instructions if ins.callee}
    direct = {name for name in targets if fast and scalar_leaf(functions[name])}
    for name in functions:
        if name in direct:
            yield from leaf(functions[name], ids[name], types)
    depth = CALL_LIMIT if targets - direct else 1
    yield f"enum {{ CALL_LIMIT = {CALL_LIMIT}, DEPTH = {depth}, WIDTH = {width} }};"
    yield "typedef struct { size_t resume, index; Value v[WIDTH]; } Frame;"
    yield "static void clear_frame(Frame *f) {"
    yield "    for (size_t i = 0; i < WIDTH; ++i) move_to(&f->v[i], scalar(0));"
    yield "}"
    yield "static Outcome unwind(Frame *stack, Frame *f, const char *code, const char *message) {"
    yield "    for (;;) { clear_frame(f); if (f == stack) break; --f; }"
    yield "    return (Outcome){scalar(0), code, message};"
    yield "}"
    resource = string(Diagnostic("E_RESOURCE").json())
    yield f"static const char *resource_error = {resource};"
    yield "static Outcome dispatch(Frame *stack, size_t entry, const Value *args) {"
    yield "    Frame *frame = stack;"
    yield "    Value result;"
    yield "    (void)args;"
    yield "    switch (entry) {"
    for name, fn in functions.items():
        yield f"    case {ids[name]}:"
        for i, p in enumerate(fn.blocks[0].params):
            yield f"        {var(p)} = retain(args[{i}]);"
        yield f"        goto f{ids[name]}_b0;"
    yield "    default: abort();"
    yield "    }"

    site = 0
    resumes = []
    for name, fn in functions.items():
        prefix = f"f{ids[name]}_b"
        uses = use_counts(fn) if fast else None
        for index, block in enumerate(fn.blocks):
            yield f"{prefix}{index}:"
            groups = (pipelines(block.instructions, uses, direct) if fast
                      else ([ins] for ins in block.instructions))
            for group in groups:
                ins = group[0]
                if len(group) > 1:
                    lines = fused(group, name, ids)
                elif ins.callee:
                    params = functions[ins.callee].blocks[0].params
                    if ins.callee not in direct:
                        resumes.append(site)
                    lines = call(ins, name, types, site, ids[ins.callee], params, ins.callee in direct)
                    site += 1
                else:
                    lines = instruction(ins, name, types)
                for line in lines:
                    yield "    " + line
            match block.end:
                case Return(value):
                    yield f"    result = retain({var(value)});"
                    yield "    goto finish;"
                case Branch(cond, yes, no):
                    yield f"    if ({var(cond)}.n) goto {prefix}{yes}; else goto {prefix}{no};"
                case Jump(target, args):
                    for param, arg in zip(fn.blocks[target].params, args, strict=True):
                        yield f"    {var(param)} = retain({var(arg)});"
                    yield f"    goto {prefix}{target};"
    yield "resource:"
    yield '    return unwind(stack, frame, "E_RESOURCE", resource_error);'
    yield "finish:"
    yield "    clear_frame(frame);"
    yield "    if (frame == stack) return (Outcome){result, NULL, NULL};"
    yield "    --frame;"
    yield "    switch (frame->resume) {"
    for index in resumes:
        yield f"    case {index}: goto resume{index};"
    yield "    default: abort();"
    yield "    }"
    yield "}"
    yield "static Outcome compute(size_t entry, const Value *args) {"
    yield "    Frame *stack = calloc(DEPTH, sizeof(Frame));"
    yield '    if (!stack) return (Outcome){scalar(0), "E_RESOURCE", resource_error};'
    yield "    Outcome answer = dispatch(stack, entry, args);"
    yield "    free(stack);"
    yield "    return answer;"
    yield "}"


def signature(fn, types):
    ids = ", ".join(str(types[t]) for t in fn.inputs)
    return f"{len(fn.inputs)}, (const int[]){{{ids or '0'}}}"


def main(fn, entry, types):
    yield "int main(void) {"
    yield "    signal(SIGPIPE, SIG_IGN);"
    yield f"    Value args[{max(1, len(fn.inputs))}] = {{0}};"
    yield "    Reader r = reader(NULL);"
    yield f"    bool valid = read_args(&r, args, {signature(fn, types)});"
    yield "    Outcome answer = {0};"
    yield f"    if (valid) answer = compute({entry}, args);"
    yield f"    for (size_t i = 0; i < {len(fn.inputs)}; ++i) release(args[i]);"
    yield "    if (!valid) return input_failure(&r, resource_error);"
    yield "    if (answer.code) return report(answer);"
    yield f"    print_value(stdout, answer.value, {types[fn.output]});"
    yield "    release(answer.value);"
    yield r"    putchar('\n');"
    yield "    return finish_output();"
    yield "}"


def literal(value):
    return string(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def test_main(functions, ids, types, tests):
    width = max([1] + [len(f.inputs) for f in functions.values()])
    yield "static int check_test(size_t index, size_t entry, size_t count, const int *signature,"
    yield "                      int type, const char *input, const char *value,"
    yield "                      const char *error, const char *prefix) {"
    yield f"    Value args[{width}] = {{0}};"
    yield "    Outcome expected = {scalar(0), error, NULL}, got = {0};"
    yield "    Reader r = reader(input);"
    yield "    bool valid = read_args(&r, args, count, signature);"
    yield "    if (valid && value) {"
    yield "        r = reader(value);"
    yield "        valid = read_value(&r, type, &expected.value) && r.c == EOF;"
    yield "    }"
    yield "    if (valid) got = compute(entry, args);"
    yield "    for (size_t i = 0; i < count; ++i) release(args[i]);"
    yield "    int status = 0;"
    yield r'    if (!valid) { fprintf(stderr, "%s\n", resource_error); status = 70; }'
    yield '    else if (got.code && !strcmp(got.code, "E_RESOURCE")) status = report(got);'
    yield "    else if (!matches(got, expected)) {"
    yield r'        printf("{\"passed\":%zu,\"failed\":1}\n", index);'
    yield "        status = finish_output();"
    yield "        if (!status) { mismatch(got, expected, type, prefix); status = 2; }"
    yield "    }"
    yield "    release(got.value);"
    yield "    release(expected.value);"
    yield "    return status;"
    yield "}"
    yield "int main(void) {"
    yield "    signal(SIGPIPE, SIG_IGN);"
    yield "    int status = 0;"
    for i, (name, test) in enumerate(tests):
        fn = functions[name]
        output = types[fn.output]
        expected = ("NULL, " + string(test.expected) if test.failure
                    else literal(test.expected) + ", NULL")
        prefix = string(Diagnostic("E_TEST", test.span, fn=name).json()[:-1])
        yield f"    status = check_test({i}, {ids[name]}, {signature(fn, types)}, {output},"
        yield f"                        {literal(test.args)}, {expected}, {prefix});"
        yield "    if (status) return status;"
    yield f'    puts("{{\\"passed\\":{len(tests)},\\"failed\\":0}}");'
    yield "    return finish_output();"
    yield "}"


def emit_graph(functions, entry=None, tests=None, *, fast=False):
    signatures = {name: fn.signature for name, fn in functions.items()}
    for name, fn in functions.items():
        require(fn.name == name, "inconsistent link name")
        verify(fn, signatures)
    ids = {name: i for i, name in enumerate(functions)}
    types, width = layout(functions)
    runtime = ROOT / "runtime"
    wrapper = (main(functions[entry], ids[entry], types) if tests is None
               else test_main(functions, ids, types, tests))
    return "\n".join([f"#define P_TEST {int(tests is not None)}", f"#define P_FAST {int(fast)}",
                      (runtime / "values.h").read_text(encoding="utf-8"),
                      *descriptors(types), (runtime / "json.h").read_text(encoding="utf-8"),
                      *kernel(functions, ids, types, width, fast), *wrapper, ""])


def emit(fn: Function, tests=None, *, fast=False):
    cases = None if tests is None else [(fn.name, test) for test in tests]
    return emit_graph({fn.name: fn}, fn.name, cases, fast=fast)
