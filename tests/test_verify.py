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

    def test_enum_and_tuple_domain(self):
        prefix = "enum Color red blue fn [tuple Color int] main [tuple Color int] t "
        self.prove(prefix + "return [tuple nth 0 t nth 1 t] out == result t", "proved")
        bad = self.prove(prefix + "return t out == nth 0 result (Color red)",
                         "counterexample", "E_OUT")
        self.assertEqual(bad.diagnostic.info["args"][0][0], "blue")
        self.prove(prefix + "in and != nth 0 t (Color red) != nth 0 t (Color blue) return t",
                   "vacuous")

    def test_dict_lookup_and_growth(self):
        self.prove("fn dict int int main dict int int d int k v in < len d 100 "
                   "return put d k v out == lookup result k some v", "proved")
        self.prove("fn dict int int main dict int int d int k v in has d k "
                   "return put d k v out == len result len d", "proved")
        self.prove("fn bool main int k return == [dict int int k 0 k 1] [dict int int k 1] "
                   "out result", "proved")
        self.prove("fn bool main dict bool int d in == len d 1 return has d true out result",
                   "counterexample", "E_OUT")
        self.prove("enum Key a b fn int main dict Key int d in > len d 2 return 0", "vacuous")

    def test_set_membership_order_and_cardinality(self):
        self.prove("fn set int main set int s int k return remove s k out not has result k",
                   "proved")
        self.prove("fn set int main set int s int k in < len s 100 return insert s k "
                   "out has result k", "proved")
        self.prove("fn bool main int a b return == [set int a b] [set int b a] out result",
                   "proved")
        self.prove("fn int main int a b return len [set int a b] out == result if == a b 1 2",
                   "proved")
        self.prove("fn int main set bool s in == len s 3 return 0", "vacuous")
        # A failed search for a smaller witness must not imply vacuity.
        self.prove("fn int main set int s in == len s 3 return len s out == result 3", "proved")
        self.prove("fn int main set int s in == len s 3 return len s out <= result 2",
                   "counterexample", "E_OUT")
        bad = self.prove("fn set int main set int s in == s [set int 1 2] return s "
                         "out == to_vec result [vec int 1 2]", "counterexample", "E_OUT")
        self.assertEqual(bad.diagnostic.info["args"], [[2, 1]])

    def test_independent_membership_in_map(self):
        # A shared position across both callbacks would incorrectly exclude
        # this input, making the false postcondition appear safe.
        source = ("fn bool present set int s return has s 1 "
                  "fn array 2 bool main return map present "
                  "[array 2 set int [set int 0 1] [set int 1]] ")
        self.prove(source + "out == result [array 2 bool true true]", "proved")
        self.prove(source + "out false", "counterexample", "E_OUT")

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
        chain = " ".join(f"fn int step{i} return (step{i+1})" for i in range(1023))
        self.prove(chain + " fn int step1023 return 1 fn int main return (step1)", "proved")
        self.prove(chain + " fn int step1023 return 1 fn int main return (step0)",
                   "counterexample", "E_CALL_DEPTH")

    def test_unknown_and_limits(self):
        for text in ["fn int main return (main)",
                     "fn int main vec int xs return sum map zero xs fn int zero int x return 0",
                     "fn int main int n in >= n 0 return repeat id n 0 fn int id int x return x",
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
                         "fn bool empty in false return true fn int rec return (rec)")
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

    def test_records_pairs_and_variants(self):
        src = ("type Box pair bool range 2 5 item opt res int bool state "
               "fn int main Box b "
               "in first field item b "
               "return match field state b some res int bool r "
               "match r ok int n n err bool flag if flag 1 0 "
               "none wide second field item b ")
        bad = self.prove(src + "out >= result 0", "counterexample", "E_OUT")
        box, = bad.diagnostic.info["args"]
        self.assertTrue(box["item"][0])
        self.assertIn(box["item"][1], range(2, 6))
        self.assertLess(box["state"]["some"]["ok"], 0)
        self.prove("type T int x opt bool y fn T main T t return (T field x t field y t) "
                   "out == t result", "proved")
        self.prove("fn bool main opt int a in == a none int "
                   "return match a some int x == div x 0 0 none true out result", "proved")
        self.prove("fn int main range 1 5 a in == wide a 6 return 1", "vacuous")
        self.prove("fn int main int a return match fit 0 9 a some range 0 9 n wide n none 0 "
                   "out and >= result 0 <= result 9", "proved")

    def test_arrays_and_vectors(self):
        self.prove("fn array 2 int main array 2 int a "
                   "return match fix 2 to_vec a some array 2 int b b none [array 2 int 0 0] "
                   "out == result a", "proved")
        self.prove("fn bool main vec int xs int i return != at xs i none int "
                   "out == result and >= i 0 < i len xs", "proved")
        self.prove("fn vec int main vec int xs in < len xs 2147483647 "
                   "return push xs 5 out == at result len xs some 5", "proved")
        self.prove("fn vec pair bool int main vec bool a vec int b return zip a b "
                   "out == len result min len a len b", "proved")
        self.prove("fn int main array 0 int a return sum a out == result 0", "proved")
        self.prove("fn int main return sum [vec int 2147483647 1 -1]", "counterexample", "E_OVERFLOW")
        self.prove("fn bool main return == sort [vec int 4 1 2] [vec int 1 2 4] out result", "proved")
        self.prove("fn vec int main vec int xs in <= len xs 3 return sort xs "
                   "out == len xs len result", "proved")
        self.prove("fn int main array 2 int a return sum a", "counterexample", "E_OVERFLOW")
        self.prove("fn int main vec int xs in == len xs 0 return sum xs out == result 0", "proved")

    def test_unicode_and_sequence_equality(self):
        self.prove('fn bool main return == at "🙂é" 0 some "🙂" out result', "proved")
        self.prove('fn str main str s in <= len s 25 return concat s "🙂" '
                   'out == at result len s some "🙂"', "proved")
        self.prove('fn bool main vec str xs return == concat xs [vec str] xs out result', "proved")
        self.prove('fn bool main return == none int none int out result', "proved")
        bad = self.prove('fn str main str text in == text "🙂" return text out == len result 2',
                         "counterexample", "E_OUT")
        self.assertEqual(bad.diagnostic.info["args"], ["🙂"])
        self.prove("fn vec int main return [vec int 1 2] out == result [vec int 1 3]",
                   "counterexample", "E_OUT")

    def test_arbitrary_length_map(self):
        self.prove("fn int id int x return x fn vec int main vec int xs "
                   "return map id xs out == result xs", "proved")
        self.prove("fn int flat int x return 0 fn vec int main vec int xs "
                   "in > len xs 100 return map flat xs out == at result 99 some 0", "proved")
        bad = self.prove("fn int dec int x in > x 0 return - x 1 "
                         "fn vec int main vec int xs in == len xs 40 return map dec xs",
                         "counterexample", "E_IN")
        self.assertEqual(len(bad.diagnostic.info["args"][0]), 40)
        self.prove("fn vec int main vec int xs return push xs 5", "unknown")

    def test_map_cannot_hide_incomplete_callback_in_replay(self):
        prefix = ("fn int id int x return x fn int costly int n in >= n 0 "
                  "return repeat id n 0 fn vec int main return map costly ")
        with patch("lamal.verify.execute") as replay:
            result = self.prove(prefix + "[vec int 1 500000] out false", "unknown")
            replay.assert_not_called()
            self.assertIn("iteration bound", result.diagnostic.info["reason"])
        self.prove(prefix + "[vec int 1 2] out false", "counterexample", "E_OUT")
        self.prove(prefix + "[vec int] out false", "counterexample", "E_OUT")

    def test_expanding_sequence_terms_respect_symbolic_budget(self):
        source = ("fn vec int dup vec int xs return concat xs xs "
                  "fn vec int grow int x return repeat dup 10 [vec int x] "
                  "fn vec vec int main return map grow [vec int 1] out false")
        result = self.prove(source, "unknown", node_limit=1000)
        self.assertIn("limit", result.diagnostic.info["reason"])

    def test_deadline_is_checked_during_replay(self):
        now = [0]

        def replay(*args, **kwargs):
            now[0] = 4
            return execute(*args, **kwargs)

        with patch("lamal.verify.monotonic", side_effect=lambda: now[0]), \
                patch("lamal.verify.execute", side_effect=replay):
            result = self.prove("fn int main return 0 out false", "unknown")
        self.assertEqual(result.diagnostic.info["reason"], "timeout")

    def test_higher_order_and_limits(self):
        self.prove("fn bool positive int x return > x 0 "
                   "fn vec int main array 3 int xs return filter positive xs "
                   "out <= len result 3", "proved")
        self.prove("fn int add int x y return + x y "
                   "fn int main return fold add 1 [vec int 2 3] out == result 6", "proved")
        pred = "fn bool hit int x assert != x 0 return == x 1 "
        self.prove(pred + "fn opt int main return find hit [vec int 2 1 0] out == result some 1",
                   "proved")
        self.prove(pred + "fn opt int main return find hit [vec int 0 1]", "counterexample", "E_ASSERT")
        self.prove("fn int inc int a return + 1 a fn int main return repeat inc -2 0",
                   "counterexample", "E_COUNT")
        self.prove("fn int inc int a return + 1 a fn int main int n in and >= n 0 <= n 5 "
                   "return repeat inc n 0 out == result n", "proved")
        self.prove("fn int main vec int xs in == len xs 33 return sum xs", "unknown")
        self.prove("fn int main vec int xs in == len xs 4097 return 1 out false", "unknown")
        self.prove("fn int main vec int xs return if false sum xs 1", "proved")
        self.prove("fn int main vec int xs in == len xs 1 return sum xs out false",
                   "counterexample", "E_OUT")
        self.prove("fn int main vec int xs in == len xs 0 return sum xs out false",
                   "counterexample", "E_OUT")
