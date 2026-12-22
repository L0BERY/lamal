"""Preserve checked failures, control flow and source identity across optimization."""
import json
import os
import subprocess

from tests.support import P, ROOT, program
from tests.test_modules import ProjectTest, cli
from lamal.backend.c11 import emit_graph
from lamal.diagnostics import Diagnostic
from lamal.driver import compile_c
from lamal.ir import Branch, dump
from lamal.ir.lower import lower, lower_project
from lamal.ir.optimize import PASSES, optimize
from lamal.ir.verify import verify
from lamal.reference import execute


class Optimization(ProjectTest):
    def optimized(self, source):
        fn = lower(program(source))
        before = dump(fn)
        after = optimize({fn.name: fn})[fn.name]
        self.assertEqual(dump(fn), before)
        verify(after)
        return after

    def test_constant_folding_and_no_reassociation(self):
        for expression, expected in (("div -7 3", -2), ("mod -7 3", -1),
                                     ("mod -2147483648 -1", 0), ("+ 4 * 3 2", 10)):
            fn = self.optimized("fn int f return " + expression)
            ins, = fn.blocks[0].instructions
            self.assertEqual((ins.op, ins.literal), ("const", expected))
        for expr, op in (("div 1 0", "div"), ("mod 2 0", "mod"),
                         ("div -2147483648 -1", "div"), ("+ + 2147483647 1 -1", "+")):
            fn = self.optimized("fn int f return " + expr)
            self.assertIn(op, [i.op for i in fn.blocks[0].instructions])

    def test_reachability_and_liveness(self):
        fn = self.optimized("fn int f int x let int unused min 4 x let int eager div 1 x "
                            "return + if == 1 1 3 div 2 0 4")
        self.assertFalse(any(isinstance(b.end, Branch) for b in fn.blocks))
        text = dump(fn)
        self.assertNotIn("min ", text)
        self.assertEqual(text.count("div "), 1)
        self.assertIn("const 7", text)
        self.assertNotIn("const 2", text)
        fn = self.optimized("fn int f int a b return + * a b * a b")
        self.assertEqual(dump(fn).count(" = * "), 1)
        fn = self.optimized("fn int f int x bool take return if take div 1 x div 1 x")
        self.assertEqual(dump(fn).count(" = div "), 2)

    def test_every_pass_against_reference(self):
        path = self.write("stages", """
            fn int adjust int x in >= x 0 return + x 1 out > result x
            fn int main int x y
            let int eager div 7 y
            let int unused max x y
            let int z if true (adjust x) div 1 0
            return if and != x 0 > y 0 + * z 2 * z 2 mod -2147483648 -1
        """)
        project = self.session.analyze(path)
        root = project.entry("main")
        graph = lower_project(project)
        for stage in range(len(PASSES) + 1):
            current = optimize(graph, PASSES[:stage])
            exe = self.directory / "program"
            compile_c(emit_graph(current, root.qualified, fast=True), exe, "2")
            for args in [[0, 0], [1, 0], [-4, 1], [2147483647, 1], [600000000, 1],
                         [0, -1], [4, -1], [5, 1]]:
                run = subprocess.run([exe], input=json.dumps(args).encode(), capture_output=True,
                                     timeout=5)
                try:
                    value = execute(root, args, project.functions)
                except Diagnostic as exc:
                    self.assertEqual((run.returncode, run.stdout, json.loads(run.stderr)),
                                     (3, b"", exc.info))
                else:
                    self.assertEqual((run.returncode, run.stdout, run.stderr),
                                     (0, f"{value}\n".encode(), b""))

    def test_direct_leaf_depth_and_failure_location(self):
        path = self.write("depth", """
            fn int step int x assert != x -1 return + x 1
            fn int main int n times x
            return if == n 0 repeat step times x (main - n 1 times x)
        """)
        self.compare(path, "main", [([1022, 1, 5], 6), ([1023, 0, 5], 5),
                                    ([1023, 1, 5], "E_CALL_DEPTH"), ([2, 1, -1], "E_ASSERT"),
                                    ([3, 2, 2147483646], "E_OVERFLOW")])

    def test_build_report_and_reproducibility(self):
        path = self.write("info", "fn int main int x let int unused max 1 x return + 3 4")
        exe = self.directory / "app"
        report = json.loads(cli("build", path, "-O2", "--report", "-o", exe).stdout)
        self.assertEqual(report["compiler"], "lamal")
        self.assertTrue(report["gcc"] and report["target"])
        self.assertEqual(report["flags"], ["-std=c11", "-O2"])
        self.assertGreater(report["before"]["instructions"], report["after"]["instructions"])
        self.assertEqual(report["passes"], [p.__name__ for p in PASSES])
        for kind in ("c", "ir"):
            outputs = []
            for cwd, locale, seed in [(ROOT, "C", "77"), (self.directory, "C.UTF-8", "31")]:
                target = self.directory / ("out." + kind)
                subprocess.run([P, "build", path, "-O2", "--emit", kind, "-o", target],
                               env=dict(os.environ, LC_ALL=locale, PYTHONHASHSEED=seed),
                               cwd=cwd, check=True, timeout=10)
                outputs.append(target.read_bytes())
            self.assertEqual(*outputs)

    def test_source_extension_and_migration_protection(self):
        legacy = self.write("source", "fn int main return 1").with_suffix(".p")
        legacy.write_text("fn int main return 2")
        cli("check", legacy, status=64)
        cli("build", legacy.with_suffix(".la"), "-o", legacy, status=70)
        self.assertEqual(legacy.read_text(), "fn int main return 2")
        self.error("use source2 fn int main return 0", "E_MODULE")
