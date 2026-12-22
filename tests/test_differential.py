"""Cross-check pure semantics, both C optimization levels and independent examples."""
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.support import ROOT, program
from lamal.backend.c11 import emit
from lamal.diagnostics import Diagnostic
from lamal.driver import compile_c
from lamal.ir.lower import lower
from lamal.ir.optimize import optimize
from lamal.reference import execute

sys.path.insert(0, str(ROOT / "experiment"))
from measure import CASES, variants

ORACLES = {
    "add": lambda x, y: x+y,
    "square": lambda x: x*x,
    "linear": lambda a, x, b: a*x+b,
    "delta": lambda x, y: (x-y)**2,
    "dot": lambda a, b, x, y: a*x+b*y,
    "positive": lambda x: x > 0,
    "equal": lambda x, y: x == y,
    "inside": lambda x, lo, hi: lo <= x <= hi,
    "outside": lambda x, lo, hi: not lo <= x <= hi,
    "larger": max,
    "sign": lambda x: (x > 0) - (x < 0),
    "clamp": lambda x, lo, hi: lo if x < lo else min(x, hi),
}


class Differential(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.exe = Path(work.name) / "native"

    def compare(self, source, samples, oracle=None):
        checked = program(source)
        raw = lower(checked)
        optimized = optimize({raw.name: raw})[raw.name]
        samples = list(samples)
        for optimization in ("0", "2"):
            code = emit(optimized if optimization == "2" else raw, fast=optimization == "2")
            compile_c(code, self.exe, optimization)
            for args in samples:
                with self.subTest(source=source, opt=optimization, args=args):
                    result = subprocess.run([self.exe], input=json.dumps(args), capture_output=True,
                                            text=True, timeout=5)
                    try:
                        expected = execute(checked, args)
                    except Diagnostic as exc:
                        if oracle:
                            raise
                        self.assertEqual(result.returncode, 3)
                        self.assertEqual(result.stdout, "")
                        self.assertEqual(json.loads(result.stderr), exc.info)
                    else:
                        if oracle:
                            self.assertEqual(json.dumps(expected), json.dumps(oracle(*args)))
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout, json.dumps(expected) + "\n")
                        self.assertEqual(result.stderr, "")

    def test_original_234(self):
        count = 0
        for case in CASES:
            source = variants(*case)["group"]
            samples = list(product((-2, 0, 3), repeat=len(case[2].split())))
            self.compare(source, samples, ORACLES[case[0]])
            count += len(samples)
        self.assertEqual(count, 234)

    def test_arithmetic_limits(self):
        values = [-2147483648, -2147483647, -1, 0, 1, 2, 2147483647]
        for op in ("+", "-", "*", "div", "mod", "min", "max"):
            self.compare(f"fn int f int a b return {op} a b", product(values, repeat=2))

    def test_control_and_order(self):
        nums = [-2147483648, -1, 0, 1, 2147483647]
        for name in ("contracts", "guarded", "first_error"):
            self.compare((ROOT / "examples/scalar" / f"{name}.la").read_text(),
                         product(nums, repeat=2))
        source = ("fn bool f bool a b c int x y "
                  "let bool z if a == b c not b "
                  "return or and z != a c and not z >= div x y 1")
        self.compare(source, product([True, False], [True, False], [True, False], nums, nums))
        self.compare("fn int f int x y let int dead div x y return * y 2", product(nums, repeat=2))
