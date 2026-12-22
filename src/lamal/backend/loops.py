"""Fuse single-use scalar pipelines while retaining eager error priority."""
from collections import Counter

from .instructions import failure, scalar, var
from ..ir import Branch, Jump, Return


def use_counts(fn):
    uses = Counter()
    for block in fn.blocks:
        for ins in block.instructions:
            uses.update(ins.args)
        match block.end:
            case Return(value) | Branch(value, _, _):
                uses[value] += 1
            case Jump(_, args):
                uses.update(args)
    return uses


def pipelines(instructions, uses, direct):
    """Fuse only adjacent producers with one use in the same basic block."""
    pending = []
    for ins in instructions:
        producer = (ins.op in ("map", "filter") and ins.callee in direct
                    and uses[ins.result] == 1)
        consumer = ins.op in ("sum", "len") or (ins.op == "fold" and ins.callee in direct)
        if pending and (producer or consumer) and ins.args[-1] == pending[-1].result:
            pending.append(ins)
            if consumer:
                yield pending
                pending = []
            continue
        for single in pending:
            yield [single]
        pending = []
        if producer:
            pending.append(ins)
        else:
            yield [ins]
    for single in pending:
        yield [single]


def fused(stages, name, ids):
    """Earlier stages run to completion even if a later stage fails first."""
    first, last = stages[0], stages[-1]
    src = var(first.args[0])
    start = var(last.args[0]) if last.op == "fold" else scalar(last.result.kind, "0")
    yield "{ /* fused collection loop */"
    yield f"    const Object *source = {src}.obj;"
    yield "    if (source->len && frame - stack == CALL_LIMIT - 1) " + failure(first, "E_CALL_DEPTH", name)
    yield f"    Value acc = {start};"
    yield f"    size_t failed = {len(stages)};"
    yield "    Outcome pending = {0};"
    yield "    for (size_t i = 0; i < source->len; ++i) {"
    yield "        Value item = item_at(source, i);"
    for index, ins in enumerate(stages):
        if index:
            yield f"        if (failed == {index}) continue;"
        if ins.op == "len":
            yield "        ++acc.n;"
        elif ins.op == "sum":
            kind = ins.result.kind.upper()
            yield f"        if (!accumulate(&acc, item, K_{kind})) failed = {index};"
        else:
            args = "acc, item" if ins.op == "fold" else "item"
            yield "        {"
            yield f"            Outcome step = leaf{ids[ins.callee]}({args});"
            if index:
                yield f"            if (step.code) {{ failed = {index}; pending = step; continue; }}"
            else:
                yield "            if (step.code) return unwind(stack, frame, step.code, step.diagnostic);"
            if ins.op == "filter":
                yield "            if (!step.value.n) continue;"
            else:
                target = "acc" if ins.op == "fold" else "item"
                yield f"            {target} = step.value;"
            yield "        }"
    yield "    }"
    yield "    if (pending.code) return unwind(stack, frame, pending.code, pending.diagnostic);"
    if last.op == "sum":
        yield f"    if (failed == {len(stages) - 1}) " + failure(last, "E_OVERFLOW", name)
    yield f"    {var(last.result)} = acc;"
    yield "}"
