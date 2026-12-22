from dataclasses import replace
import json
import random
import subprocess

from tests.support import ROOT
from tests.test_modules import ProjectTest, cli
from lamal.backend.c11 import emit_graph
from lamal.diagnostics import Diagnostic
from lamal.editor import fill
from lamal.ir.lower import lower_project
from lamal.ir.verify import InvalidIR
from lamal.reference import execute
from tools.check_spec import DIAGNOSTIC


def canonical(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


class CompositeValues(ProjectTest):
    def test_examples(self):
        for path in sorted((ROOT / "examples/v1").glob("*.la")):
            project = self.session.analyze(path)
            count = 0
            for fn in project.functions.values():
                for test in fn.tests:
                    count += 1
                    with self.subTest(path=path.name, fn=fn.name, test=count):
                        if test.failure:
                            with self.assertRaises(Diagnostic) as ctx:
                                execute(fn, test.args, project.functions)
                            self.assertEqual(ctx.exception.code, test.expected)
                        else:
                            actual = execute(fn, test.args, project.functions)
                            self.assertEqual(canonical(actual), canonical(test.expected))
            self.assertGreater(count, 0)
            for opt in ("-O0", "-O2"):
                self.assertEqual(json.loads(cli("test", path, opt).stdout),
                                 {"passed": count, "failed": 0})

    def test_nominal_records_and_cache(self):
        library = self.write("prices", "type Item int price count")
        path = self.write("app", """
            use prices
            type Box prices.Item item
            fn int main Box b return field price field item b
        """)
        project = self.compare(path, "main", [([{"item": {"count": 2, "price": 7}}], 7)])
        self.assertEqual(project.root.interface()["records"],
                         [{"name": "Box", "fields": [("item", "prices.Item")]}])
        library.write_text("type Item int count price")
        self.compare(path, "main", [([{"item": {"price": 7, "count": 2}}], 7)])
        library.write_text("type Item str price int count")
        self.error(path.read_text(), "E_TYPE")
        with self.assertRaises(Diagnostic) as ctx:
            self.session.analyze(path)
        self.assertEqual(ctx.exception.code, "E_TYPE")
        self.error("use prices type Item str price int count "
                   "fn bool f Item a prices.Item b return == a b", "E_TYPE")

    def test_invalid_shapes_and_signatures(self):
        for source, code in [
            ("type A B b type B C c type C opt A a", "E_TYPE_CYCLE"),
            ("type A B b type B opt A a", "E_TYPE_CYCLE"),
            ("type A vec A children", "E_TYPE_CYCLE"),
            ("type A int a a", "E_DUP"),
            ("type A int x type A int y", "E_DUP"),
            ("type A int a fn int f A x return field b x", "E_FIELD"),
            ("type A int a fn A f return (A)", "E_ARITY"),
            ("fn range 5 4 f return 4", "E_RANGE"),
            ("fn int f return wide bound 0 1 2", "E_RANGE"),
            ("fn int f return bound 0 5 3", "E_TYPE"),
            ("fn array -1 str f return [array 0 str]", "E_RANGE"),
            ("fn vec int f return [vec int 1 true]", "E_TYPE"),
            ("fn vec int f return push [array 0 int] 1", "E_TYPE"),
            ("fn int f return sum [vec bool]", "E_TYPE"),
            ("fn bool f return == [array 0 int] [vec int]", "E_TYPE"),
            ("fn int f int x return match some 1 some int x x none 0", "E_DUP"),
            ("fn int f return match some 1 some int x x none x", "E_UNKNOWN"),
            ("fn int f return match some 1 some str x 1 none 0", "E_TYPE"),
            ("fn int f return match none int some int x false none 0", "E_TYPE"),
            ("fn int f int x return x fn vec int g return filter f [vec int]", "E_TYPE"),
            ("fn int f int x return x fn int g return fold f 1 [vec int]", "E_ARITY"),
            ("fn bool f int x return true fn int g return repeat f 0 1", "E_TYPE"),
            ("fn int f return 0 test first pair 0 1", "E_LITERAL"),
            ("fn vec int f return [vec int] test [vec int + 1 2]", "E_LITERAL"),
        ]:
            with self.subTest(source=source):
                self.error(source, code)

    def test_long_record_graph(self):
        declarations = " ".join(f"type T{i} T{i+1} a b" for i in range(1200))
        path = self.write("deep", declarations + " type T1200 int x fn T0 main T0 t return t")
        graph = lower_project(self.session.analyze(path))
        self.assertEqual(emit_graph(graph, "deep.main").count(".kind=K_RECORD"), 1201)
        self.error(declarations + " type T1200 opt T0 x", "E_TYPE_CYCLE")

    def test_holes_in_variants_and_record_fields(self):
        path = self.write("message", """
            type Text str value
            fn pair Text str main opt str v
            return match v some str s pair (Text ?) s none ?
        """)
        project = self.session.analyze(path, partial=True)
        a, b = [h.info for h in project.holes]
        self.assertEqual((a["exp"], b["exp"]), ("str", "pair Text str"))
        self.assertEqual(a["scope"], {"v": "opt str", "s": "str"})
        self.assertNotIn("s", b["scope"])
        done = fill(self.session, project, {0: b"s", 1: b'pair (Text "") "none"'})
        self.assertEqual(execute(done.entry("main"), [{"some": "ok"}]), [{"value": "ok"}, "ok"])
        self.assertFalse(done.holes)

    def test_variant_guards_and_ir_signatures(self):
        path = self.write("check", """
            fn int main res int int v return match v ok int x x err int x - 0 x
            fn bool positive int n return > n 0
            fn vec int all vec int xs return filter positive xs
        """)
        project = self.session.analyze(path)
        for name, changes in [("check.main", {"literal": 1}), ("check.all", {"callee": "check.main"})]:
            graph = lower_project(project)
            block = graph[name].blocks[1 if name == "check.main" else 0]
            block.instructions[0] = replace(block.instructions[0], **changes)
            with self.assertRaises(InvalidIR):
                emit_graph(graph, name)

    def test_range_variant_and_lazy_match(self):
        path = self.write("bounds", """
            fn pair int res str str main int x
            let int y match fit -3 3 x some range -3 3 n wide n none 9
            let res str str v if == y 9 err str str "E_IN" ok str str "ok"
            let str s match v ok str z z err str z z
            assert == s if == y 9 "E_IN" "ok"
            return pair y v
            test 9 pair 9 err str str "E_IN"

            fn int lazy opt int v
            return match v some int x x none div 1 0
        """)
        self.compare(path, "main", [([x], [x, {"ok": "ok"}]) for x in range(-3, 4)]
                     + [([4], [9, {"err": "E_IN"}]), ([-4], [9, {"err": "E_IN"}])])
        self.compare(path, "lazy", [([{"some": 5}], 5), ([{"none": True}], "E_DIV_ZERO")])

    def test_string_value_distinct_from_error(self):
        path = self.write("outcome", """
            fn str main bool valid in valid return "E_IN"
            test true "E_IN"
            test false fails E_IN
            test false "E_IN"
        """)
        result = cli("test", path, status=2)
        self.assertEqual(json.loads(result.stdout), {"passed": 2, "failed": 1})
        problem = json.loads(result.stderr)
        DIAGNOSTIC.validate(problem)
        self.assertEqual(problem["exp"], {"value": "E_IN"})
        self.assertEqual(problem["got"], {"error": "E_IN"})

    def test_unicode(self):
        path = self.write("unicode", r'''
            fn pair int opt str main str s int i
            let str text concat "" s
            assert == text s
            return pair len text at text i
            test "🙂" 0 pair 1 some "🙂"
        ''')
        cases = []
        for s in ["", "я🙂é", '"\\/\n\r\t??!', "\x7f\u0080\u07ff\u0800\ud7ff\ue000\uffff\U0010ffff"]:
            for i in range(-1, len(s) + 1):
                cases.append(([s, i], [len(s), {"some": s[i]} if 0 <= i < len(s) else {"none": True}]))
        self.compare(path, "main", cases)

    def test_json_boundary(self):
        path = self.write("input", """
            type Row range -1 1 n array 1 opt res str bool tags
            fn pair Row vec str main pair Row vec str value return value
        """)
        exe = self.directory / "run"
        cli("build", path, "-o", exe, "-O2")
        data = br'[[{"tags":[{"some":{"ok":"\ud83d\ude42\/\u0009"}}],"\u006e":-1},[]]]'
        good = [{"n": -1, "tags": [{"some": {"ok": "🙂/\t"}}]}, []]
        for raw in (data, canonical([good])):
            result = subprocess.run([exe], input=raw, capture_output=True, check=True, timeout=5)
            self.assertEqual(result.stdout, canonical(good))
        bad_strings = [br"\u0000", br"\udc00", br"\ud800", br"\ud800\u00aa", br"\u001f",
                       br"\b", br"\f", br"\x", br"\uX0", b"\x00", b"\t", b"\xf0\x80\x80\x80",
                       b"\xc0\xaf", b"\xe0\x80\x80", b"\xed\xa0\x80", b"\xf4\x90\x80\x80", b"\x80", b"\xf0"]
        invalid = [data.replace(br"\ud83d\ude42", s) for s in bad_strings]
        invalid.extend([
            data.replace(br'"\u006e":-1', tail) for tail in
            [b'"n":1,"n":0', br'"n":1,"\u006e":0', b'"n":-2', b'"n":true', b'"n":0.0', b'"z":0']
        ])
        invalid.extend([b'[[{"n":1,"tags":' + tags + b'},[]]]' for tags in
                        [b'[]', b'[null]', b'[{"none":false}]', b'[{"some":{"err":1}}]',
                         b'[{"none":true,"none":true}]', b'[{"some":{"ok":"","err":false}}]',
                         b'[{"some":{"ok":""}},{"none":true}]']])
        for raw in invalid + [data[:-1], data + b"\0", data.replace(b",[]", b""), data.replace(b",[]", b",[],1")]:
            with self.subTest(raw=raw):
                proc = subprocess.run([exe], input=raw, capture_output=True, timeout=5)
                self.assertEqual((proc.returncode, proc.stdout), (3, b""))
                info = json.loads(proc.stderr)
                DIAGNOSTIC.validate(info)
                self.assertEqual(info["code"], "E_INPUT")

    def test_collection_shapes(self):
        path = self.write("sequence", """
            type R vec int raw sorted opt array 2 int fixed vec pair int str pairs
            fn R main vec int xs array 2 str ys
            let vec int merged concat xs push [vec int] 1
            let vec int ordered sort merged
            let opt array 2 int fixed fix 2 xs
            let vec pair int str pairs zip xs ys
            return (R xs ordered fixed pairs)
            out == xs field raw result

            fn vec int zero vec int xs
            return match fix 0 xs some array 0 int a to_vec sort a none xs
        """)
        rng = random.Random(37)
        cases = []
        for n in [0, 1, 2, 3, 10, 25] * 5:
            xs = rng.choices([-2147483648, -15, 0, 1, 2147483647], k=n)
            ys = ["a", "б"]
            cases.append(([xs, ys], {"raw": xs, "sorted": sorted(xs + [1]),
                                     "fixed": {"some": xs} if n == 2 else {"none": True},
                                     "pairs": [list(p) for p in zip(xs, ys)]}))
        self.compare(path, "main", cases)
        self.compare(path, "zero", [([[]], []), ([[1]], [1])])

    def test_first_error_and_short_circuit(self):
        path = self.write("callbacks", """
            fn bool accept int x in != x -1 assert != x -2 return > x 0
            fn opt int main vec int xs return find accept xs
            fn int total vec int xs return sum xs
            fn int inc int a return + a 1
            fn int advance int x return repeat inc -1 div 1 x
        """)
        self.compare(path, "main", [([[]], {"none": True}), ([[0, 0]], {"none": True}),
                                     ([[0, 4, -1]], {"some": 4}), ([[0, -2, -1]], "E_ASSERT"),
                                     ([[-1, -2]], "E_IN")])
        self.compare(path, "total", [([[]], 0), ([[2147483647, 1, -1]], "E_OVERFLOW"),
                                      ([[-2147483648, -1, 1]], "E_OVERFLOW"), ([[1, -1]], 0)])
        self.compare(path, "advance", [([0], "E_DIV_ZERO"), ([1], "E_COUNT")])

    def test_aliases_across_calls_and_loops(self):
        path = self.write("nested", """
            fn vec str append vec str acc str s return push acc s
            fn vec str copy vec str xs return fold append [vec str] xs
            fn bool keep vec str xs return > len xs 0
            fn vec vec str identity vec vec str xs return xs
            fn vec vec str main vec vec str xs
            let vec vec str ys map copy xs
            assert == xs ys
            return repeat identity 5 filter keep ys
            out == result filter keep xs
        """)
        self.compare(path, "main", [([[]], []), ([[[], ["a"], ["b", "c"], []]], [["a"], ["b", "c"]])])

    def test_callback_recursion_limit(self):
        path = self.write("cycle", """
            fn vec int main vec int xs return map step xs
            fn int step int x return if == x 0 0 sum (main [vec int - x 1])
        """)
        self.compare(path, "main", [([[1, 511, 2]], [0, 0, 0]), ([[0, 512]], "E_CALL_DEPTH")])

    def test_record_cache_preserves_old_project(self):
        dep = self.write("shapes", "type X int x")
        path = self.write("app", "use shapes fn shapes.X main shapes.X t return t")
        before = self.session.analyze(path)
        dep.write_text("type X bool x")
        after = self.session.analyze(path)
        self.assertEqual(after.root.exports["main"].ret.items, ("bool",))
        self.assertEqual(before.entry("main").result.kind.items, ("int",))
        self.assertEqual(before.root.exports["main"].ret.items, ("int",))
        self.assertEqual(execute(before.entry("main"), [{"x": 1}]), {"x": 1})
        self.assertIs(after.entry("main"), self.session.analyze(path).entry("main"))

    def test_deep_record_execution(self):
        depth = 1200
        declarations = "".join(f"type T{i} T{i+1} a\n" for i in range(depth))
        path = self.write("deep", declarations + f"type T{depth} int value\n"
                          "fn bool main T0 x y return == x y")
        raw = b'{"a":' * depth + b'{"value":0}' + b'}' * depth
        self.assertEqual(cli("run", path, data=b'[' + raw + b',' + raw + b']').stdout, b'true\n')
        fn = self.session.analyze(path).entry("main")

        def nested(value):
            v = {"value": value}
            for _ in range(depth):
                v = {"a": v}
            return v

        self.assertTrue(execute(fn, [nested(0), nested(0)]))
        self.assertFalse(execute(fn, [nested(0), nested(1)]))
        with self.assertRaises(Diagnostic) as ctx:
            execute(fn, [nested(True), nested(0)])
        self.assertEqual(ctx.exception.info["path"], "/0" + "/a" * depth + "/value")

    def test_input_path_in_schema_order(self):
        path = self.write("paths", "type R int n bool flag fn int main vec R rows return 0")
        for data, expected in [
            (b'[[{"flag":1,"n":false}]]', "/0/0/n"),
            (b'[[{"n":1,"flag":true},{"flag":0,"n":2}]]', "/0/1/flag"),
        ]:
            proc = cli("run", path, data=data, status=3)
            self.assertEqual(json.loads(proc.stderr)["path"], expected)

    def test_reordered_json_with_nested_values(self):
        path = self.write("fields", """
            type R int n opt res str bool payload vec int xs
            fn R main R row return row
        """)
        exe = self.directory / "run"
        cli("build", path, "-o", exe)
        value = {"n": 2, "payload": {"some": {"ok": 'a"b\\c,}🙂'}}, "xs": [1, 2]}
        reordered = {k: value[k] for k in reversed(value)}
        for text in (canonical([reordered]), json.dumps([reordered], indent=2).encode()):
            proc = subprocess.run([exe], input=text, capture_output=True, check=True, timeout=5)
            self.assertEqual(proc.stdout, canonical(value))
        reordered["payload"] = {"some": {"err": 1}}
        proc = subprocess.run([exe], input=canonical([reordered]), capture_output=True, timeout=5)
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(json.loads(proc.stderr)["path"], "/0/payload/some/err")
