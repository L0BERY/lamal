from itertools import count

from . import Block, Branch, EXITS, Function, Instruction, Jump, Return, Value
from .verify import verify
from ..types import Expr, Program
from ..ops import HIGHER


class Builder:
    def __init__(self, program):
        self.ids = count()
        self.env = {s.uid: self.value(s.kind) for s in program.params}
        self.blocks = [Block(tuple(self.env.values()))]
        self.current = self.blocks[0]

    def value(self, kind):
        return Value(next(self.ids), kind)

    def new_block(self, *params):
        self.blocks.append(Block(params))
        return len(self.blocks) - 1

    def expr(self, expr: Expr) -> Value:
        if expr.op == "ref":
            return self.env[expr.value.uid]
        if expr.op in ("if", "and", "or", "match"):
            cond = self.expr(expr.args[0])
            if expr.op == "match":
                variant = cond
                cond = self.value("bool")
                self.current.instructions.append(Instruction("is_left", (variant,), cond, expr.span))
            yes, no = self.new_block(), self.new_block()
            self.current.end = Branch(cond, yes, no)
            # Delay creation of the join until both subgraphs are complete.
            # All jumps point forward, even for nested conditional expressions.
            self.current = self.blocks[yes]
            if expr.op == "match":
                self.payload(expr.value[0], variant, 0, expr.span)
            left = cond if expr.op == "or" else self.expr(expr.args[1])
            left_exit = self.current
            self.current = self.blocks[no]
            if expr.op == "match" and len(expr.value) == 2:
                self.payload(expr.value[1], variant, 1, expr.span)
            right = cond if expr.op == "and" else self.expr(expr.args[-1])
            result = self.value(expr.kind)
            join = self.new_block(result)
            left_exit.end = Jump(join, (left,))
            self.current.end = Jump(join, (right,))
            self.current = self.blocks[join]
            return result
        # Operand emission can change the current block.
        args = tuple(self.expr(a) for a in expr.args)
        result = self.value(expr.kind)
        callee = expr.value if expr.op in HIGHER | {"call"} else None
        literal = expr.value if expr.op in {"const", "project"} else None
        self.current.instructions.append(Instruction(
            expr.op, args, result, expr.span, EXITS.get(expr.op, ()), literal, callee))
        return result

    def payload(self, symbol, variant, side, span):
        value = self.value(symbol.kind)
        self.current.instructions.append(Instruction("payload", (variant,), value, span, literal=side))
        self.env[symbol.uid] = value


def lower(program: Program, signatures=None) -> Function:
    builder = Builder(program)
    for step in program.steps:
        value = builder.expr(step.expr)
        if step.target:
            builder.env[step.target.uid] = value
        else:
            builder.current.instructions.append(Instruction(
                step.op, (value,), None, step.span, EXITS[step.op]))
    builder.current.end = Return(builder.env[program.result.uid])
    fn = Function(program.qualified, tuple(s.kind for s in program.params),
                  program.result.kind, builder.blocks)
    verify(fn, signatures)
    return fn


def lower_project(project):
    if project.holes:
        raise project.holes[0]
    signatures = {name: (tuple(p.kind for p in f.params), f.result.kind)
                  for name, f in project.functions.items()}
    return {name: lower(program, signatures) for name, program in project.functions.items()}
