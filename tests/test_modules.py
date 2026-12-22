from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.support import P, ROOT
from lamal.backend.c11 import emit_graph
from lamal.diagnostics import Diagnostic
from lamal.driver import compile_c
from lamal.ir import dump
from lamal.ir.lower import lower_project
from lamal.ir.optimize import optimize
from lamal.ir.verify import InvalidIR
from lamal.modules import Session
from lamal.reference import execute
from tools.check_spec import DIAGNOSTIC


def cli(*args, data=b"", status=0):
    proc = subprocess.run([P, *args], input=data, capture_output=True, timeout=20)
    if proc.returncode != status:
        raise AssertionError((args, proc.returncode, proc.stderr))
    if status == 0 and proc.stderr:
        raise AssertionError(proc.stderr)
    return proc


class ProjectTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="граф .la ")
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.session = Session()

    def write(self, name, text):
        path = self.directory / f"{name}.la"
        path.write_text(text, encoding="utf-8")
        return path

    def error(self, source, code):
        with self.assertRaises(Diagnostic) as ctx:
            self.session.analyze(self.write("root", source))
        self.assertEqual(ctx.exception.code, code)
        DIAGNOSTIC.validate(ctx.exception.info)
        return ctx.exception

    def compare(self, path, entry, cases):
        project = self.session.analyze(path)
        root = project.entry(entry)
        ir = lower_project(project)
        exe = self.directory / "тест"
        for opt in ("0", "2"):
            code = emit_graph(optimize(ir) if opt == "2" else ir, root.qualified, fast=opt == "2")
            compile_c(code, exe, opt)
            for args, expected in cases:
                with self.subTest(entry=entry, args=args, opt=opt):
                    run = subprocess.run([exe], input=json.dumps(args), text=True, timeout=15,
                                         capture_output=True)
                    if isinstance(expected, str):
                        with self.assertRaises(Diagnostic) as ctx:
                            execute(root, args, project.functions)
                        self.assertEqual(ctx.exception.code, expected)
                        self.assertEqual(run.returncode, 3, run.stderr)
                        self.assertEqual(run.stdout, "")
                        actual = json.loads(run.stderr)
                        DIAGNOSTIC.validate(actual)
                        self.assertEqual(actual, ctx.exception.info)
                    else:
                        result = execute(root, args, project.functions)
                        self.assertEqual(json.dumps(result), json.dumps(expected))
                        self.assertEqual(run.returncode, 0, run.stderr)
                        self.assertEqual(run.stdout, json.dumps(result, ensure_ascii=False,
                                                                separators=(",", ":")) + "\n")
        return project


class Graph(ProjectTest):
    def test_examples(self):
        path = ROOT / "examples/modules/main.la"
        project = self.compare(path, "main", [([0], 0), ([5], 5), ([14], 28), ([-1], "E_IN")])
        self.assertEqual(list(project.units), ["arithmetic", "parity", "main"])
        summary = cli("test", path, "-O2").stdout
        self.assertEqual(json.loads(summary), {"passed": 12, "failed": 0})
        ir = self.directory / "graph.ir"
        cli("build", path, "-o", ir, "--emit", "ir")
        self.assertIn("call parity.even", ir.read_text())
        self.assertEqual(ir.read_text().count("fn arithmetic.dec "), 1)

    def test_direct_and_mutual(self):
        self.compare(ROOT / "examples/v1/recursive.la", "fact",
                     [([5], 120), ([13], "E_OVERFLOW"), ([-1], "E_IN")])
        path = self.write("mutual", """
            fn int main int n return (a n)
            fn int a int x return if == x 0 0 + 1 (b - x 1) out == x result
            fn int b int x return if == x 0 0 + 1 (a - x 1) out == x result""")
        self.compare(path, "main", [([1022], 1022), ([1023], "E_CALL_DEPTH")])

    def test_depth_and_contracts(self):
        path = self.write("rec", """
            fn int count int n
            return if == n 0 0 + 1 (count - n 1)
            out == n result
            test 1023 1023
            test 1024 fails E_CALL_DEPTH

            fn int withpost int n
            return if == n 0 0 (withpost - n 1)
            out (valid result)

            fn bool valid int x return == x 0
        """)
        before = sys.getrecursionlimit()
        self.compare(path, "count", [([1023], 1023), ([1024], "E_CALL_DEPTH")])
        self.compare(path, "withpost", [([1022], 0), ([1023], "E_CALL_DEPTH")])
        self.assertEqual(sys.getrecursionlimit(), before)
        self.assertEqual(json.loads(cli("test", path).stdout)["passed"], 2)

    def test_argument_order(self):
        self.write("lib", """
            fn int unsafe int x return div 7 x
        """)
        path = self.write("order", """
            use lib
            fn int pick int a b in false return a
            fn int main int x y return (pick (lib.unsafe x) * y 2)
        """)
        self.compare(path, "main", [([0, 2147483647], "E_DIV_ZERO"),
                                    ([1, 2147483647], "E_OVERFLOW"), ([1, 5], "E_IN")])
        diag = json.loads(cli("run", path, data=b"[0,0]", status=3).stderr)
        self.assertEqual((diag["file"], diag["fn"]), ("lib.la", "lib.unsafe"))
        self.assertEqual((self.directory/"lib.la").read_bytes()[diag["start"]:diag["end"]], b"div")

    def test_last_frame_argument_is_evaluated_before_depth_check(self):
        path = self.write("limit", """
            fn int main int n
            return (main if == n 0 div 1 0 - n 1)
        """)
        self.compare(path, "main", [([1023], "E_DIV_ZERO"), ([1024], "E_CALL_DEPTH")])

    def test_argument_values_and_nested_postconditions(self):
        path = self.write("post", """
            fn int f int a b return - a b out == result - a b
            fn int g int a return (f a 2) out != result 1
            fn int main int a b return (f (g a) (f (g b) (g a)))
        """)
        self.compare(path, "main", [([5, 6], 2), ([3, 0], "E_OUT"), ([4, 3], "E_OUT")])

    def test_calls_in_all_positions(self):
        path = self.write("positions", """
            fn int main int x
            in (positive x)
            let int y (twice (twice x))
            assert (positive y)
            return if or (positive x) (bomb) + (twice x) y 0
            out == result (six x)
            fn int twice int x return + x x
            fn int six int x return * 6 x
            fn bool positive int x return > x 0
            fn bool bomb return == div 1 0 1
        """)
        self.compare(path, "main", [([0], "E_IN"), ([7], 42), ([2147483647], "E_OVERFLOW")])

    def test_resolution(self):
        self.write("a", "fn int get return 1")
        self.write("b", "use a fn int get return + 1 (a.get)")
        path = self.write("root", "use b use a fn int get return 3 "
                          "fn int main return + (get) + (a.get) (b.get)")
        self.compare(path, "main", [([], 6)])
        for src, code in [
            ("use b fn int f return (a.get)", "E_SCOPE"),
            ("use a fn int f return (get)", "E_UNKNOWN"),
            ("use a fn int f return (a.missing)", "E_UNKNOWN"),
            ("use a use a fn int f return 1", "E_DUP"),
            ("use nosuch fn int f return 1", "E_MODULE"),
            ("use root fn int f return 1", "E_IMPORT_CYCLE"),
            ("fn int f return 1 fn int f return 2", "E_DUP"),
            ("fn int f return (f 2)", "E_ARITY"),
            ("fn int f int a return (f false)", "E_TYPE"),
            ("fn int f return (root.f)", "E_SCOPE"),
        ]:
            with self.subTest(source=src):
                self.error(src, code)
        self.write("a", "use b fn int get return + 1 true")
        cycle = self.error("use b fn int f return 0", "E_IMPORT_CYCLE")
        self.assertEqual(cycle.span.file, "a.la")

    def test_dependency_tests_order_and_protection(self):
        dep = self.write("a", "fn int f return 1 test 1 test 2")
        path = self.write("root", "use a fn int main return 3 test 4")
        proc = cli("test", path, status=2)
        self.assertEqual(json.loads(proc.stdout), {"passed": 1, "failed": 1})
        self.assertEqual(json.loads(proc.stderr)["fn"], "a.f")
        self.assertEqual(json.loads(cli("run", path, "--entry", "a.f", status=1).stderr)["code"], "E_ENTRY")
        before = dep.read_bytes()
        cli("build", path, "-o", dep, status=70)
        self.assertEqual(before, dep.read_bytes())

    def test_cache(self):
        self.write("dep", "fn int value return 1 out > result 0")
        path = self.write("root", "use dep fn int main return (dep.value)")
        first = self.compare(path, "main", [([], 1)])
        self.write("dep", "fn int value return 2 out > result 0")
        second = self.compare(path, "main", [([], 2)])
        self.assertIs(first.entry("main"), second.entry("main"))
        self.assertEqual(self.session.hits, 1)
        self.write("dep", "fn int value return 2 out > result 1")
        third = self.session.analyze(path)
        self.assertIsNot(second.entry("main"), third.entry("main"))
        self.write("dep", "fn bool value return true")
        with self.assertRaises(Diagnostic) as ctx:
            self.session.analyze(path)
        self.assertEqual(ctx.exception.code, "E_TYPE")

    def test_corrupt_link(self):
        path = self.write("root", "fn int f return (g) fn int g return 2 fn bool b return true")
        ir = lower_project(self.session.analyze(path))
        block = ir["root.f"].blocks[0]
        self.assertIn("call root.g", dump(ir["root.f"]))
        for key in ("root.b", "root.missing"):
            block.instructions[0] = replace(block.instructions[0], callee=key)
            with self.assertRaises(InvalidIR):
                emit_graph(ir, "root.f")
