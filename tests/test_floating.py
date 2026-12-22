"""Numerical agreement of the interpreter, both C paths and the SMT model."""
from dataclasses import replace
import json
import math
import random
import struct
import subprocess

from tests.test_modules import ProjectTest, cli
from lamal.diagnostics import Diagnostic
from lamal.ir.lower import lower_project
from lamal.ir.verify import InvalidIR, verify
from lamal.reference import execute
from lamal.verify import verify_function


class Floating(ProjectTest):
    def test_syntax_types_and_editor(self):
        for word in ("f32", "f64", "bytes"):
            self.error(f"fn int {word} return 0", "E_SYNTAX")
            self.error(f"fn int f return (utils.{word})", "E_LEX")
        for token in ("01.2", ".3", "1.", "1e", "1e+", "1_2.0", "0x1.2", "+2.0"):
            self.error("fn f64 f return " + token, "E_LEX")
        for source in ("fn f32 f return 0.1", "fn int f return 1e1",
                       "fn f64 f return + 1 1.0", "fn bool f return == f32 1 1.0",
                       "fn f64 f return mod 1.0 0.5", "fn f32 f return f32 true",
                       "fn f64 f return sum [vec bool]"):
            self.error(source, "E_TYPE")
        for expression in ("1e309", "f32 3.5e38", "f64 -1e999999", "f32 " + "9"*5000):
            self.error("fn bool f return == " + expression + " ?", "E_RANGE")
        src = self.write("holes", "fn f32 main f32 x return + x ? out < result ?")
        info = [json.loads(line) for line in cli("holes", src).stdout.splitlines()]
        self.assertEqual([x["exp"] for x in info], ["f32", "f32"])
        self.assertEqual(json.loads(cli("interface", src).stdout)["functions"][0]["ret"], "f32")
        self.assertIn(b"return + x f32 0.1", cli("fill", src, "--hole", "0", data=b"f32 0.1").stdout)

    def test_rounding_ties_and_subnormals(self):
        src = self.write("limits", """
            fn f32 main f32 x return x
            test f32 1.000000059604644775390625 f32 1
            test f32 1.0000000596046447753906250001 f32 1.00000011920928955078125
            test f32 1.000000178813934326171875 f32 1.0000002384185791015625
            test f32 -1e-100 f32 0
            fn f64 half f64 x return div x 2.0
            test 5e-324 0.0
            test 1e-323 5e-324
        """)
        fn = self.session.analyze(src).entry("main")
        for case in fn.tests:
            self.assertEqual(execute(fn, case.args), case.expected)
        exe = self.directory / "run"
        for opt in ("-O0", "-O2"):
            self.assertEqual(json.loads(cli("test", src, opt).stdout)["passed"], 6)
            cli("build", src, opt, "-o", exe)
            for token, value in [(b"1.0000000596046447753906250001", 1 + 2**-23),
                                 (b"-0", 0.0), (b"-1e-100", 0.0), (b"1e-45", 2**-149),
                                 (b"0." + b"0"*100 + b"1", 0.0), (b"3.4028235e38", (2-2**-23)*2**127)]:
                proc = subprocess.run([exe], input=b"[" + token + b"]", capture_output=True,
                                      check=True, timeout=5)
                self.assertEqual(proc.stdout, (json.dumps(value) + "\n").encode())
            for bad in (b"NaN", b"Infinity", b"-inf", b"1e39", b"01", b"1.e2", b".5",
                        b"1e", b"+0", b"true", b'"2"', b"0x1p2", b"1e309"):
                proc = subprocess.run([exe], input=b"[" + bad + b"]", capture_output=True, timeout=5)
                self.assertEqual((proc.returncode, proc.stdout), (3, b""))
                self.assertEqual(json.loads(proc.stderr)["path"], "/0")
        for bad in [True, float("inf"), float("nan"), 1e99, "0.5"]:
            with self.assertRaises(Diagnostic):
                execute(fn, [bad])

    def test_checked_arithmetic_and_no_contraction(self):
        src = self.write("ops", """
            fn f32 main f32 x y z return + * x y z
            fn f64 divide f64 x y return div x y
            fn f64 eager let f64 unused * 1.0e308 2.0 return 0.0
            fn f32 lazy return if true f32 1 div f32 1 f32 0
            fn f32 square f32 x return * x x
            fn f32 total vec f32 xs return sum map square xs
            fn vec f64 ordered vec f64 xs return sort xs
        """)
        # A fused multiply-add would produce a nonzero result.
        self.compare(src, "main", [([1+2**-23, 1-2**-23, -1], 0.0),
                                   ([3e38, 2, -3e38], "E_OVERFLOW"),
                                   ([2**-149, 0.5, 0], 0.0)])
        self.compare(src, "divide", [([1, 0], "E_DIV_ZERO"), ([0, -0.0], "E_DIV_ZERO"),
                                     ([-1, 3], -1/3), ([1e308, 0.1], "E_OVERFLOW")])
        self.compare(src, "eager", [([], "E_OVERFLOW")])
        self.compare(src, "lazy", [([], 1.0)])
        self.compare(src, "total", [([[]], 0.0), ([[2, 0.5]], 4.25),
                                    ([[1.5e19, 1.5e19]], "E_OVERFLOW"), ([[3e38]], "E_OVERFLOW")])
        self.compare(src, "ordered", [([[1.25, -0.0, -1.5, 1e-80]], [-1.5, 0.0, 1e-80, 1.25])])

    def test_conversions(self):
        src = self.write("casts", """
            fn u64 narrow f64 x return u64 x
            fn i64 signed f64 x return i64 x
            fn u8 byte f32 x return u8 x
            fn f32 small f64 x return f32 x
            fn f32 direct u64 x return f32 x
            fn f64 large u64 x return f64 x
        """)
        self.compare(src, "narrow", [([-0.5], 0), ([-1.0], "E_OVERFLOW"),
                                     ([2.0**64], "E_OVERFLOW"), ([255.99], 255)])
        self.compare(src, "signed", [([-2.0**63], -(2**63)), ([2.0**63], "E_OVERFLOW"), ([-2.9], -2)])
        self.compare(src, "byte", [([255.9], 255), ([256], "E_OVERFLOW")])
        self.compare(src, "small", [([1e99], "E_OVERFLOW"), ([1 + 2**-24], 1.0)])
        self.compare(src, "direct", [([2**63 + 2**39 + 1], float(2**63 + 2**40))])
        self.compare(src, "large", [([2**64 - 1], float(2**64))])

    def test_random_finite_roundtrips(self):
        rng = random.Random(705)
        for kind, fmt, width in [("f32", ">f", 4), ("f64", ">d", 8)]:
            values = [struct.unpack(fmt, rng.randbytes(width))[0] for _ in range(250)]
            values = [x for x in values if math.isfinite(x)]
            if kind == "f64":
                # Check both sides of the asymmetric rounding interval.
                values += [sign * 2.0**e for e in range(-1074, 1024) for sign in (-1, 1)]
            src = self.write("bits", f"fn vec {kind} main vec {kind} xs return xs")
            self.compare(src, "main", [([values], values)])

    def test_reject_invalid_ir_constants(self):
        src = self.write("invalid", "fn f32 main return f32 1")
        fn = lower_project(self.session.analyze(src))["invalid.main"]
        block = fn.blocks[0]
        for bad in (float("nan"), float("inf"), -0.0, 0.1, 1):
            block.instructions[0] = replace(block.instructions[0], literal=bad)
            with self.assertRaises(InvalidIR):
                verify(fn)

    def test_ieee_proofs_and_replay(self):
        for text, expected in [
            ("f32 main f32 x return + x f32 0 out == result x", "proved"),
            ("f64 main f64 x return x out == result x", "proved"),
            ("f32 main return + f32 16777216 f32 1 out == result f32 16777216", "proved"),
            ("f64 main return + 0.1 0.2 out == result 0.3", "E_OUT"),
            ("f32 main f32 x return * x f32 2", "E_OVERFLOW"),
            ("f64 main f64 x return div 1.0 x", "E_DIV_ZERO"),
            ("f32 main f64 x return f32 x", "E_OVERFLOW"),
            ("u8 main f32 x in == x f32 -0.5 return u8 x out == result u8 0", "proved"),
            ("f32 main return f32 u64 9223372586610589697 out == result f32 9223373136366403584", "proved"),
            ("f32 main return sum [vec f32 f32 0.1 f32 0.2] out == result f32 0.3", "proved"),
            ("f64 main f64 x in != x x return x", "vacuous"),
        ]:
            with self.subTest(text=text):
                src = self.write("proof", "fn " + text)
                project = self.session.analyze(src)
                fn = project.entry("main")
                result = verify_function(fn, project.functions)
                if expected.startswith("E_"):
                    self.assertEqual(result.status, "counterexample", result.summary(fn.qualified))
                    self.assertEqual(result.diagnostic.info["reason"], expected)
                    self.compare(src, "main", [(result.diagnostic.info["args"], expected)])
                else:
                    self.assertEqual(result.status, expected, result.summary(fn.qualified))
