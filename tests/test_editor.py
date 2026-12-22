import json
from pathlib import Path
import tempfile
import unittest

from tests.test_modules import cli
from tests.support import ROOT
from lamal.diagnostics import Diagnostic
from lamal.editor import fill
from lamal.ir.lower import lower_project
from lamal.modules import Session
from tools.check_spec import DIAGNOSTIC


class Editing(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "sample.la"
        self.session = Session()

    def holes(self, source):
        self.src.write_bytes(source.encode())
        doc = self.session.analyze(self.src, partial=True)
        for hole in doc.holes:
            DIAGNOSTIC.validate(hole.info)
        return [d.info for d in doc.holes]

    def test_scopes_and_numbering(self):
        source = """fn int f int a
in ?
let bool flag ?
assert ?
return if ? ? a
out ?
fn int g int b return (f ?)"""
        holes = self.holes(source)
        self.assertEqual([d["hole"] for d in holes], list(range(7)))
        self.assertEqual([d["exp"] for d in holes],
                         ["bool", "bool", "bool", "bool", "int", "bool", "int"])
        self.assertEqual(holes[1]["scope"], {"a": "int"})
        self.assertEqual(holes[3]["scope"], {"a": "int", "flag": "bool"})
        self.assertEqual(holes[5]["scope"], {"a": "int", "result": "int"})
        self.assertEqual(holes[6]["scope"], {"b": "int"})
        self.assertEqual([json.loads(s) for s in cli("holes", self.src).stdout.splitlines()], holes)

    def test_constraints(self):
        holes = self.holes("fn bool f return == if ? ? ? if ? ? ?")
        self.assertEqual([d["exp"] for d in holes], ["bool", None, None, "bool", None, None])
        self.assertEqual(holes[2]["related"], [1, 4, 5])
        self.assertEqual(holes[4]["related"], [1, 2, 5])
        changed = cli("fill", self.src, "--hole", "4", data=b"false").stdout
        remaining = self.holes(changed.decode())
        self.assertEqual([d["exp"] for d in remaining], ["bool"] * 5)
        self.assertTrue(all("related" not in d for d in remaining))
        holes = self.holes("fn bool f return == == ? ? == ? ?")
        self.assertEqual([d["related"] for d in holes], [[1], [0], [3], [2]])

    def test_snapshot_and_bytes(self):
        raw = "# я?🙂\r\nfn int main int x\r\nreturn + ? ? # ?\r\ntest 4 9\r\n".encode()
        self.src.write_bytes(raw)
        updated = cli("fill", self.src, "--hole", "1", data=b"  + 1 x\n").stdout
        self.assertEqual(updated, raw.replace(b"+ ? ?", b"+ ? + 1 x"))
        self.assertEqual(self.src.read_bytes(), raw)
        self.src.write_bytes(updated)
        hole = json.loads(cli("holes", self.src, "--compact").stdout)
        start = updated.index(b"? +")
        self.assertEqual(hole, ["E_HOLE", "sample.la", start, start+1, "int", [0, {"x": "int"}, []]])
        complete = cli("fill", self.src, "--hole", "0", data=b"x").stdout
        self.src.write_bytes(complete)
        self.assertEqual(cli("holes", self.src).stdout, b"")
        self.assertEqual(json.loads(cli("test", self.src).stdout)["passed"], 1)

    def test_reject_invalid_patches(self):
        original = b"fn int main int x return ? test 3 3"
        self.src.write_bytes(original)
        for value in (b"", b"?", b"+ x ?", b"x # change", b"x return 1", b"x test 0 0",
                      b"x out false", b"x fn int hidden return 1", b"x x", b"+ x", b"\xff"):
            with self.subTest(value=value):
                proc = cli("fill", self.src, "--hole", "0", data=value, status=1)
                self.assertEqual(proc.stdout, b"")
                self.assertEqual(json.loads(proc.stderr)["code"], "E_PATCH")
        for index in ("-1", "1"):
            proc = cli("fill", self.src, "--hole", index, data=b"x", status=1)
            self.assertEqual(json.loads(proc.stderr)["code"], "E_PATCH")
        proc = cli("fill", self.src, "--hole", "0", "--compact", data=b"false", status=1)
        self.assertEqual(json.loads(proc.stderr)[-2:], ["int", "bool"])
        self.assertEqual(original, self.src.read_bytes())

    def test_batch(self):
        draft = ROOT / "examples/editor/batch.la"
        changed = cli("fill", draft, "--batch", data=b'{"2":"- a b","0":"x","1":"y"}').stdout
        self.src.write_bytes(changed)
        self.assertEqual(cli("check", self.src).stdout, b"")
        self.assertEqual(json.loads(cli("test", self.src).stdout)["passed"], 4)
        for data in (b'{"0":"x","0":"y"}', b'{"0":"x","1":"true"}',
                     b'{"0":"x","9":"true"}', b'{}', b'[]', b'{"0":"?"}', b'{"0":1}'):
            proc = cli("fill", draft, "--batch", data=data, status=1)
            self.assertEqual(proc.stdout, b"")
            self.assertIn(json.loads(proc.stderr)["code"], ["E_PATCH", "E_TYPE"])

    def test_import_context_and_snapshot(self):
        dep = self.root / "helpers.la"
        dep.write_text("fn int inc int a return + 1 a test 3 4")
        self.src.write_text("use helpers fn int main int x in >= x 0 "
                            "let int tmp 777 return (helpers.inc ?) out >= result x test 2 3")
        iface = json.loads(cli("interface", self.src).stdout)
        self.assertEqual(iface, {"v": 1, "module": "sample", "uses": ["helpers"], "records": [],
                                 "functions": [{"name": "main", "args": [["x", "int"]], "ret": "int",
                                                "in": ">= x 0", "out": ">= result x"}]})
        ctx = json.loads(cli("holes", self.src, "--context").stdout)
        self.assertEqual(ctx["calls"]["helpers.inc"], [["int"], "int"])
        self.assertEqual(ctx["expression"], "(helpers.inc ?)")
        self.assertNotIn("777", json.dumps(ctx))
        self.assertNotIn("test", json.dumps(ctx))
        project = self.session.analyze(self.src, partial=True)
        with self.assertRaises(Diagnostic):
            lower_project(project)
        dep.write_text("fn bool inc bool a return a")
        patched = fill(self.session, project, {0: b"x"})
        self.assertEqual(patched.holes, ())
        with self.assertRaises(Diagnostic):
            self.session.analyze(self.src, raw=patched.root.source.raw)

    def test_incomplete_dependency_and_build(self):
        self.src.write_text("use dep fn int main return ?")
        dep = self.root / "dep.la"
        dep.write_text("fn int foo return ?")
        for cmd in ("holes", "interface", "check", "test"):
            problem = json.loads(cli(cmd, self.src, status=1).stderr)
            self.assertEqual((problem["code"], problem["file"]), ("E_HOLE", "dep.la"))
        dep.write_text("fn int foo return 42")
        exe = self.root / "app"
        result = cli("build", self.src, "-o", exe, status=1)
        self.assertEqual(json.loads(result.stderr)["code"], "E_HOLE")
        self.assertFalse(exe.exists())
        self.src.write_text("fn int f return ? fn int g return false")
        self.assertEqual(json.loads(cli("holes", self.src, status=1).stderr)["code"], "E_TYPE")

    def test_equivalent_type_invalid_logic(self):
        draft = ROOT / "examples/editor/choose.la"
        self.src.write_bytes(cli("fill", draft, "--hole", "0", data=b"< x y").stdout)
        self.assertEqual(json.loads(cli("test", self.src, status=2).stderr)["got"], {"error": "E_OUT"})
        self.src.write_bytes(cli("fill", draft, "--hole", "0", data=b"> x y").stdout)
        self.assertEqual(json.loads(cli("test", self.src).stdout)["passed"], 3)

    def test_nested_constraints(self):
        for expression, expected in [
            ("== some ? none int", ["int"]),
            ("== none int some ?", ["int"]),
            ("== pair 1 ? pair ? false", ["bool", "int"]),
            ("== if true some ? some ? some 0", ["int", "int"]),
            ("== match none int some int n some ? none some ? some false", ["bool", "bool"]),
            ("== first pair ? ? 0", ["int", None]),
            ("== some pair ? ? some pair 1 true", ["int", "bool"]),
            ("== push ? 1 [vec int]", ["vec int"]),
            ('== concat ? "a" "b"', ["str"]),
        ]:
            with self.subTest(expression=expression):
                holes = self.holes("fn bool f return " + expression)
                self.assertEqual([h["exp"] for h in holes], expected)
        holes = self.holes("fn bool f return == some ? some ?")
        self.assertEqual([h.get("related") for h in holes], [[1], [0]])
        holes = self.holes("fn bool f return == pair ? ? pair ? ?")
        self.assertEqual([h.get("related") for h in holes], [[2], [3], [0], [1]])
        holes = self.holes("fn opt array 2 int f return fix 2 ?")
        self.assertEqual(holes[0]["exp"], "vec int")

    def test_incompatible_partial_expressions(self):
        for source in ("fn int f return some ?", "fn int f return first pair true ?",
                       "fn bool f return == some ? 1", "fn int f return len pair ? 0",
                       "fn int f return push ? 1", "fn int f return at ? 1",
                       "fn bool f return == concat ? 3 0",
                       "fn int id int x return x fn int f return map id ?"):
            with self.subTest(source=source):
                self.src.write_text(source)
                with self.assertRaises(Diagnostic) as ctx:
                    self.session.analyze(self.src)
                self.assertEqual(ctx.exception.code, "E_TYPE")
                DIAGNOSTIC.validate(ctx.exception.info)

    def test_partial_fill_preserves_possible_completion(self):
        original = b"fn bool f return == some ? ?"
        self.src.write_bytes(original)
        for args, data in [(("--hole", "1"), b"1"), (("--batch",), b'{"1":"1"}')]:
            proc = cli("fill", self.src, *args, data=data, status=1)
            self.assertEqual(proc.stdout, b"")
            self.assertEqual(json.loads(proc.stderr)["code"], "E_TYPE")
            self.assertEqual(self.src.read_bytes(), original)
        valid = cli("fill", self.src, "--hole", "1", data=b"none int")
        self.assertEqual(self.holes(valid.stdout.decode())[0]["exp"], "int")

    def test_concat_index_infers_vector_only_for_non_string_items(self):
        for item, expected in [("1", "vec int"), ("true", "vec bool"),
                               ("pair 1 true", "vec pair int bool"), ('"x"', None)]:
            with self.subTest(item=item):
                holes = self.holes(f"fn bool f return == at concat ? ? 0 some {item}")
                self.assertEqual([h["exp"] for h in holes], [expected, expected])

    def test_map_links_same_shape_and_element_type(self):
        defs = ("fn int id int x return x fn bool sign int x return > x 0 "
                "fn bool keep bool x return x fn bool f return == ")
        for operands in ("map id ? map id ?", "map sign ? map sign ?",
                         "map sign map id ? map sign ?", "map id ? ?", "? map id ?"):
            with self.subTest(operands=operands):
                holes = self.holes(defs + operands)
                self.assertEqual([h.get("related") for h in holes], [[1], [0]])
        holes = self.holes(defs + "map sign ? map keep ?")
        self.assertTrue(all("related" not in h for h in holes))
        holes = self.holes(defs + "map sign ? map keep [array 0 bool]")
        self.assertEqual(holes[0]["exp"], "array 0 int")

    def test_collection_constraints(self):
        for body, expected in [
            ("== map positive ? [array 1 bool true]", ["array 1 int"]),
            ("== map positive ? [vec bool]", ["vec int"]),
            ("== map positive map next ? [vec bool]", ["vec int"]),
            ("== push ? ? [vec int]", ["vec int", "int"]),
            ("== at push ? ? 0 some true", ["vec bool", "bool"]),
            ("== zip push ? 1 push ? true [vec pair int bool]", ["vec int", "vec bool"]),
            ("== [vec int] sort ?", ["vec int"]),
            ("== at ? 0 some 1", [None]),  # Both array and vector are possible.
        ]:
            with self.subTest(body=body):
                source = ("fn bool positive int x return > x 0 fn int next int x return + x 1 "
                          "fn bool f return " + body)
                self.assertEqual([h["exp"] for h in self.holes(source)], expected)
