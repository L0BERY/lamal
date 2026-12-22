"""Check fixed-width arithmetic at the source, IR, JSON and proof boundaries."""
import json
import subprocess
from dataclasses import replace

from tests.test_modules import ProjectTest, cli
from lamal.diagnostics import Diagnostic
from lamal.editor import fill
from lamal.ir.lower import lower_project
from lamal.ir.optimize import optimize
from lamal.ir.verify import InvalidIR, verify
from lamal.reference import execute
from lamal.verify import verify_function


LIMITS = {"i64": (-(1 << 63), (1 << 63) - 1), "u8": (0, 255),
          "u32": (0, (1 << 32) - 1), "u64": (0, (1 << 64) - 1)}


class Integers(ProjectTest):
    def test_strict_types_and_literals(self):
        for kind, (lo, hi) in LIMITS.items():
            for value in (lo - 1, hi + 1, "9" * 8000):
                self.error(f"fn {kind} f return {kind} {value}", "E_RANGE")
            self.error(f"fn {kind} f return 1", "E_TYPE")
            self.error(f"fn {kind} f {kind} x return + x 1", "E_TYPE")
            self.error(f"fn bool f {kind} x return < 1 x", "E_TYPE")
            self.error(f"fn {kind} f return {kind} false", "E_TYPE")
            self.error(f"fn {kind} f return {kind} 0 test {kind} + 1 1", "E_LITERAL")
        self.error("fn u8 f return + u8 1 u32 2", "E_TYPE")
        self.error("fn int f return 2147483648", "E_RANGE")
        self.error("fn int f return wide bound 0 2147483648 1", "E_RANGE")

    def test_editor_and_lowering(self):
        path = self.write("typed", "fn i64 main u32 x return + i64 x ? out >= result ?")
        project = self.session.analyze(path, partial=True)
        self.assertEqual([h.info["exp"] for h in project.holes], ["i64", "i64"])
        self.assertEqual(project.holes[0].info["scope"], {"x": "u32"})
        self.assertEqual(project.root.interface()["functions"][0]["ret"], "i64")
        done = fill(self.session, project, {0: b"i64 1", 1: b"i64 0"})
        self.assertEqual(execute(done.entry("main"), [2**32 - 1]), 2**32)
        fn = lower_project(done)["typed.main"]
        block = fn.blocks[0]
        add = block.instructions[2]
        self.assertEqual(add.op, "+")
        block.instructions[2] = replace(add, args=(block.params[0], add.args[1]))
        with self.assertRaises(InvalidIR):
            verify(fn)

    def test_native_arithmetic(self):
        functions = []
        for kind, (lo, hi) in LIMITS.items():
            for name, op, cases in [
                ("add", "+", [(hi, 1, "E_OVERFLOW"), (hi, 0, hi)]),
                ("sub", "-", [(lo, 1, "E_OVERFLOW"), (hi, 1, hi - 1)]),
                ("mul", "*", [(hi, 2, "E_OVERFLOW"), (hi, hi, "E_OVERFLOW"), (hi, 1, hi)]),
                ("quot", "div", [(hi, 0, "E_DIV_ZERO"), (hi, 2, hi // 2)]),
                ("rem", "mod", [(hi, 0, "E_DIV_ZERO"), (hi, 2, 1)]),
                ("low", "min", [(hi, lo, lo)]), ("high", "max", [(lo, hi, hi)]),
            ]:
                functions.append(f"fn {kind} {name}_{kind} {kind} x y return {op} x y")
                if kind == "i64" and op in ("div", "mod"):
                    cases.append((lo, -1, "E_OVERFLOW" if op == "div" else 0))
                    cases.append((-7, 3, -2 if op == "div" else -1))
                for x, y, value in cases:
                    want = f"fails {value}" if isinstance(value, str) else f"{kind} {value}"
                    functions.append(f"test {kind} {x} {kind} {y} {want}")
        path = self.write("arithmetic", "\n".join(functions))
        project = self.session.analyze(path)
        count = 0
        for fn in project.functions.values():
            for case in fn.tests:
                count += 1
                if case.failure:
                    with self.assertRaises(Diagnostic) as ctx:
                        execute(fn, case.args)
                    self.assertEqual(ctx.exception.code, case.expected)
                else:
                    self.assertEqual(execute(fn, case.args), case.expected)
        for opt in ("-O0", "-O2"):
            self.assertEqual(json.loads(cli("test", path, opt).stdout), {"passed": count, "failed": 0})

    def test_nested_json_and_boundaries(self):
        path = self.write("limits", "type R i64 a u8 b u32 c u64 d fn R main R r return r")
        exe = self.directory / "run"
        fn = self.session.analyze(path).entry("main")
        low, high = (dict(zip("abcd", values)) for values in zip(*LIMITS.values()))
        for opt in ("-O0", "-O2"):
            cli("build", path, opt, "-o", exe)
            for row in (low, high):
                data = json.dumps([dict(reversed(row.items()))]).encode()
                result = subprocess.run([exe], input=data, capture_output=True, check=True, timeout=5)
                self.assertEqual(json.loads(result.stdout), row)
                self.assertEqual(execute(fn, [row]), row)
            for key in high:
                for value in (low[key] - 1, high[key] + 1, 10**80, True, 1.5):
                    row = {**high, key: value}
                    result = subprocess.run([exe], input=json.dumps([row]).encode(),
                                            capture_output=True, timeout=5)
                    self.assertEqual((result.returncode, result.stdout), (3, b""))
                    self.assertEqual(json.loads(result.stderr)["path"], "/0/" + key)
                    with self.assertRaises(Diagnostic) as ctx:
                        execute(fn, [row])
                    self.assertEqual(ctx.exception.info["path"], "/0/" + key)

    def test_collection_order_and_sum(self):
        top = 2**64 - 1
        path = self.write("collections", """
            fn u64 id u64 x return x
            fn u64 main vec u64 xs return sum map id xs
            fn vec u64 ordered vec u64 xs return sort xs
            fn i64 total array 3 i64 xs return sum xs
        """)
        self.compare(path, "main", [([[]], 0), ([[top, 0]], top), ([[top, 1]], "E_OVERFLOW")])
        self.compare(path, "ordered", [([[top, 0, 2**63, 1]], [0, 1, 2**63, top])])
        self.compare(path, "total", [([[2**63 - 1, 1, -1]], "E_OVERFLOW"),
                                     ([[-2**63, 2**63 - 1, 1]], 0)])

    def test_narrowing_and_constant_folding(self):
        path = self.write("convert", """
            fn i64 main u64 x return i64 x
            fn u64 widen i64 n return u64 n
            fn int narrow u32 n return int n
            fn u64 product return * u64 4294967295 u64 4294967295
            fn u8 eager let u8 unused u8 i64 -1 return u8 0
        """)
        project = self.compare(path, "main", [([2**63 - 1], 2**63 - 1), ([2**63], "E_OVERFLOW")])
        self.compare(path, "widen", [([-1], "E_OVERFLOW"), ([2**63 - 1], 2**63 - 1)])
        self.compare(path, "narrow", [([2**31 - 1], 2**31 - 1), ([2**31], "E_OVERFLOW")])
        self.compare(path, "eager", [([], "E_OVERFLOW")])
        graph = optimize(lower_project(project))
        product, = graph["convert.product"].blocks[0].instructions
        self.assertEqual((product.op, product.literal), ("const", (2**32 - 1)**2))

    def test_exact_proofs_and_counterexamples(self):
        for source, status in [
            ("fn u64 main u32 x return * u64 x u64 x", "proved"),
            ("fn u64 main u64 x return + x u64 1", "counterexample"),
            ("fn i64 main i64 x return div x i64 -1", "counterexample"),
            ("fn i64 main i64 x return mod x i64 -1 out == result i64 0", "proved"),
            ("fn u8 main u64 x in <= x u64 255 return u8 x", "proved"),
            ("fn u8 main u32 x return u8 x", "counterexample"),
            ("fn u8 main array 2 u8 xs return sum xs", "counterexample"),
        ]:
            with self.subTest(source=source):
                project = self.session.analyze(self.write("proof", source))
                fn = project.entry("main")
                result = verify_function(fn, project.functions)
                self.assertEqual(result.status, status, result.summary(fn.qualified))
                if status == "counterexample":
                    self.assertEqual(result.diagnostic.info["reason"], "E_OVERFLOW")
