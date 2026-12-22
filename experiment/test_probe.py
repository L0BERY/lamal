from itertools import product
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from measure import CASES, variants
from probe import Compiler, Invalid, compile_native


CLAMP = Path(__file__).with_name("clamp.la").read_text()


class ProbeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.binary = Path(temp.name) / "probe"

    def check_run(self, *args, output=None, code=None):
        p = subprocess.run([self.binary, *map(str, args)], capture_output=True, text=True)
        if code:
            self.assertEqual(p.returncode, 1)
            info = json.loads(p.stderr)
            self.assertEqual(info["code"], code)
            return info
        else:
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stdout.strip(), output)

    def test_examples(self):
        compile_native(CLAMP, self.binary)
        self.check_run("--test", output="OK 4")
        self.check_run(7, 9, 8, code="E_IN")
        self.check_run(12, 0, 9, output="9")
        self.check_run(2**31, 0, 9, code="E_ARG")

    def test_weak_contract(self):
        compile_native(CLAMP.replace("min hi max lo x", "lo"), self.binary)
        self.check_run(5, 0, 9, output="0")
        info = self.check_run("--test", code="E_TEST")
        self.assertEqual(info, dict(code="E_TEST", line=6, exp=5, got=0))
        compile_native(CLAMP.replace("min hi max lo x", "x"), self.binary)
        self.check_run(15, 0, 9, code="E_OUT")

    def test_checked_arithmetic(self):
        for op, x, y in (("+", 2**31-1, 1), ("-", -(2**31), 1), ("*", 2**30, 2),
                         ("div", 2, 0), ("div", -(2**31), -1)):
            with self.subTest(op=op, x=x, y=y):
                compile_native(f"fn int f int x y return {op} x y", self.binary)
                self.check_run(x, y, code="E_ARITH")

    def test_lazy_branches(self):
        compile_native("fn int f int x y bool ok let bool use and ok != y 0 "
                       "return if use div x y 0", self.binary)
        self.check_run(5, 0, "true", output="0")
        self.check_run(-5, 2, "true", output="-2")
        self.check_run(4, 2, "false", output="0")
        self.check_run(4, 2, 1, code="E_ARG")

    def test_hole(self):
        with self.assertRaises(Invalid) as exc:
            Compiler("fn int f int x\nreturn if ? x 0").build()
        self.assertEqual(exc.exception.info, dict(code="E_HOLE", line=2, col=11,
                                                  exp="bool", scope={"x": "int"}))

    def test_diagnostics(self):
        for body, error in [
            ("return + x true", "E_TYPE"), ("return y", "E_UNKNOWN"),
            ("return + x", "E_SYNTAX"), ("return 2147483648", "E_RANGE"),
            ("let int x 1 return x", "E_DUP"), ("return 0 out 1", "E_TYPE"),
            ("int y return x", "E_REPEAT_TYPE"), ("return x test 2 true", "E_TYPE"),
            ("return x test x 2", "E_LITERAL"), ("return x garbage", "E_SYNTAX")
        ]:
            with self.subTest(body=body), self.assertRaises(Invalid) as exc:
                Compiler("fn int f int x " + body).build()
            self.assertEqual(exc.exception.info["code"], error)

    def test_corpus(self):
        # Only the hand-written fixtures in measure.py are executed here.
        c = ["#include <stdbool.h>"]
        checks = []
        for case in CASES:
            name, _, params, *_ = case
            examples = variants(*case)
            c.append(examples["C"])
            functions = []
            for key in ("Python", "Python+types"):
                scope = {}
                exec(examples[key], scope)
                functions.append(scope[name])
            tests = [examples["group"]]
            for args in product((-2, 0, 3), repeat=len(params.split())):
                value = functions[0](*args)
                self.assertEqual(value, functions[1](*args))
                call = name + "(" + ",".join(map(str, args)) + ")"
                checks.append(f"if ({call} != {int(value)}) return 1;")
                tests.append("test " + " ".join(map(str, args)) + " " + str(value).lower())
            compile_native("\n".join(tests), self.binary)
            self.check_run("--test", output=f"OK {len(tests)-1}")
        self.assertEqual(len(checks), 234)
        c.extend(["int main(void) {", *checks, "return 0;", "}"])
        subprocess.run(["gcc", "-std=c11", "-x", "c", "-", "-o", self.binary],
                       input="\n".join(c), text=True, check=True)
        subprocess.run([self.binary], check=True)


if __name__ == "__main__":
    unittest.main()
