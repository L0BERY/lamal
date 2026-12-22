from dataclasses import replace
import unittest

from tests.support import ROOT, program
from lamal.backend.c11 import emit
from lamal.ir import Branch, Jump, Return, Value, dump
from lamal.ir.lower import lower
from lamal.ir.verify import verify, InvalidIR


class IRTests(unittest.TestCase):
    def setUp(self):
        self.fn = lower(program("fn int f bool x return if x 1 2"))
        self.entry, self.yes, self.no, self.join = self.fn.blocks

    def reject(self):
        with self.assertRaises(InvalidIR):
            verify(self.fn)
        with self.assertRaises(InvalidIR):
            emit(self.fn)

    def test_missing_terminator(self):
        self.join.end = None
        self.reject()

    def test_dominance(self):
        self.join.end = Return(self.yes.instructions[0].result)
        self.reject()

    def test_duplicate_definition(self):
        self.no.instructions[:] = self.yes.instructions
        self.reject()

    def test_arity(self):
        self.yes.end = Jump(3, ())
        self.reject()

    def test_edge_type(self):
        self.yes.end = Jump(3, self.entry.params)
        self.reject()

    def test_edge_target(self):
        self.entry.end = Branch(self.entry.params[0], 1, 200)
        self.reject()

    def test_return_type(self):
        self.join.end = Return(self.entry.params[0])
        self.reject()

    def test_unbound_id(self):
        self.join.end = Return(Value(500, "int"))
        self.reject()

    def test_unknown_op(self):
        self.yes.instructions[0] = replace(self.yes.instructions[0], op="?", literal=None)
        self.reject()

    def test_error_exit(self):
        self.fn = lower(program("fn int f return div 5 0"))
        ops = self.fn.blocks[0].instructions
        ops[-1] = replace(ops[-1], failures=())
        self.reject()

    def test_snapshots(self):
        for name in ("guarded", "first_error"):
            source = (ROOT / "examples/scalar" / f"{name}.la").read_bytes()
            golden = (ROOT / "tests/golden" / f"{name}.ir").read_text()
            self.assertEqual(dump(lower(program(source))), golden)
