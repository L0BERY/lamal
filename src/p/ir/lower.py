from itertools import count

from . import Block, Branch, EXITS, Function, Instruction, Jump, Return, Value
from .verify import verify
from ..types import Expr, Program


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
        if expr.op in ("if", "and", "or"):
            cond = self.expr(expr.args[0])
            yes, no = self.new_block(), self.new_block()
            self.current.end = Branch(cond, yes, no)
            # Delay creation of the join until both subgraphs are complete.
            # All jumps point forward, even for nested conditional expressions.
            self.current = self.blocks[yes]
            left = cond if expr.op == "or" else self.expr(expr.args[1])
            left_exit = self.current
            self.current = self.blocks[no]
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
        callee = expr.value if expr.op == "call" else None
        literal = expr.value if expr.op == "const" else None
        self.current.instructions.append(Instruction(
            expr.op, args, result, expr.span, EXITS.get(expr.op, ()), literal, callee))
        return result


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
