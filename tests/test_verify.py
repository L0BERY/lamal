"""Contract proof, exact failure replay and conservative profile boundaries."""
import json
from unittest.mock import patch

from tests.support import ROOT
from tests.test_modules import ProjectTest, cli
from lamal.diagnostics import Diagnostic
from lamal.modules import Session
from lamal.reference import execute
from lamal.verify import verify_function
from tools.check_spec import DIAGNOSTIC


class Verification(ProjectTest):
    def prove(self, source, status, code=None, **options):
        project = Session().analyze("proof.la", raw=source.encode())
        fn = project.entry("main")
        result = verify_function(fn, project.functions, **options)
        self.assertEqual(result.status, status, result.summary(fn.qualified))
        if result.diagnostic:
            DIAGNOSTIC.validate(result.diagnostic.info)
        if code:
            info = result.diagnostic.info
            self.assertEqual(info["reason"], code)
            with self.assertRaises(Diagnostic) as ctx:
                execute(fn, info["args"], project.functions)
            self.assertEqual(ctx.exception.code, code)
            self.assertEqual(ctx.exception.span, result.diagnostic.span)
        return result

    def test_strong_and_weak_contracts(self):
        path = ROOT / "examples/core/clamp.la"
        self.assertEqual(json.loads(cli("verify", path).stdout),
                         {"v": 1, "fn": "clamp.clamp", "status": "proved"})
        wrong = path.read_text().replace("clamp", "main").replace("min hi max lo x", "lo")
        bad = self.prove(wrong, "counterexample", "E_OUT")
        x, lo, hi = bad.diagnostic.info["args"]
        self.assertTrue(lo <= hi and min(hi, max(x, lo)) != lo)
        self.prove(wrong.split("out")[0] + "out >= result lo", "proved")

    def test_defined_preconditions(self):
        self.prove("fn int main int x in and != x 0 > div 1 x 0 return x", "proved")
        self.prove("fn int main int x in == div 1 x 0 return 0", "counterexample", "E_DIV_ZERO")
        self.prove("fn int main int x in < x -2147483648 return div 0 0", "vacuous")
        self.prove("fn int main in false return 1", "vacuous")
        self.prove("fn bool main bool b return b out b", "counterexample", "E_OUT")

    def test_lazy_branches_and_first_error(self):
        self.prove("fn int main int x return if == x 0 0 div 7 x", "proved")
        self.prove("fn bool main return or true == div 1 0 3", "proved")
        self.prove("fn int main int x in != x 0 assert > x 0 return x",
                   "counterexample", "E_ASSERT")
        self.prove("fn int main let int unused div 1 0 return + 2147483647 1",
                   "counterexample", "E_DIV_ZERO")
        self.prove("fn int main return + + 2147483647 1 -1", "counterexample", "E_OVERFLOW")
        self.prove("fn int main in false return div 1 0", "vacuous")

    def test_ratio_contract(self):
        path = ROOT / "examples/core/ratio.la"
        project = Session().analyze(path)
        root = project.entry("ratio")
        self.assertEqual(verify_function(root, project.functions).status, "proved")
        self.compare(path, "ratio", [([-2147483648, -1], "E_IN"), ([7, 0], "E_IN"),
                                     ([-2147483648, 1], -2147483648), ([7, -1], -7)])

    def test_checked_arithmetic(self):
        bad = self.prove("fn int main int x y in != y 0 return div x y",
                         "counterexample", "E_OVERFLOW")
        self.assertEqual(bad.diagnostic.info["args"], [-2147483648, -1])
        self.prove("fn int main int x y in != y 0 return mod x y", "proved")
        self.prove("fn int main int x return mod x -1 out == result 0", "proved")
        for a, b, q, r in [(-7, 3, -2, -1), (7, -3, -2, 1), (-7, -3, 2, -1)]:
            self.prove(f"fn int main return div {a} {b} out and == result {q} == mod {a} {b} {r}",
                       "proved")
        self.prove("fn int main int x in and >= x -10 <= x 10 return * x x out >= result 0",
                   "proved")

    def test_calls_and_contracts(self):
        helper = "fn int dec int x in > x 0 let int z - x 1 return z out < result x "
        self.prove(helper + "fn int main int x in > x 1 let int z (dec x) return (dec z) "
                   "out == result - x 2", "proved")
        self.prove(helper + "fn int main int x in == (dec x) 0 return 3",
                   "counterexample", "E_IN")
        self.prove(helper + "fn int main return (dec div 1 0)", "counterexample", "E_DIV_ZERO")
        self.prove("fn int bad int a return a out false fn int main return (bad 0)",
                   "counterexample", "E_OUT")

    def test_depth_limit(self):
        chain = " ".join(f"fn int f{i} return (f{i+1})" for i in range(1023))
        self.prove(chain + " fn int f1023 return 1 fn int main return (f1)", "proved")
        self.prove(chain + " fn int f1023 return 1 fn int main return (f0)",
                   "counterexample", "E_CALL_DEPTH")

    def test_unknown_and_limits(self):
        for text in ["fn int main return (main)", "fn int main str x return len x",
                     "fn bool main return == none int none int",
                     "fn int main return (f) fn int f return (main)"]:
            result = self.prove(text, "unknown")
            self.assertTrue(result.diagnostic.info["reason"])
        self.prove("fn int main return 1", "unknown", node_limit=0)
        self.prove("fn int main return 1", "unknown", timeout_ms=0)
        with patch("lamal.verify.execute", return_value=42):
            result = self.prove("fn int main return div 1 0", "unknown")
            self.assertIn("replay", result.diagnostic.info["reason"])
        with patch("lamal.verify.z3", None):
            self.prove("fn int main return 1", "unknown")

    def test_cli_mixed_modules_and_diagnostics(self):
        self.write("helper", "fn int f int a in > a 0 return a")
        src = self.write("app", "use helper fn int main return (helper.f 0) "
                         "fn bool empty in false return true fn str text return \"ok\"")
        proc = cli("verify", src, status=4)
        results = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([r["status"] for r in results],
                         ["proved", "counterexample", "vacuous", "unknown"])
        errors = [json.loads(line) for line in proc.stderr.splitlines()]
        for info in errors:
            DIAGNOSTIC.validate(info)
        self.assertEqual([d["code"] for d in errors], ["E_COUNTEREXAMPLE", "E_VACUOUS", "E_UNPROVED"])
        self.assertEqual(errors[0]["fn"], "app.main")
        self.assertEqual(errors[0]["file"], "helper.la")
        self.assertEqual(errors[0]["got"], {"fn": "helper.f", "code": "E_IN"})
        cli("verify", src, "--timeout-ms", "0", status=64)
        cli("verify", ROOT / "examples/editor/choose.la", status=1)
