import json
from pathlib import Path
import re
import unittest

from tests.support import ROOT, program, tree
from lamal.diagnostics import Diagnostic
from lamal.format import format_module
from lamal.modules import Session
from lamal.parser import Parser, parse
from lamal.reference import execute
from lamal.source import SourceFile
from tools.check_spec import DIAGNOSTIC, GRAMMAR, KEYWORDS, syntax
from lamal import ops


def shape(module):
    return tuple(node.shape() for node in module.declarations)


class FrontEnd(unittest.TestCase):
    def error(self, source, code):
        with self.assertRaises(Diagnostic) as ctx:
            program(source)
        diagnostic = ctx.exception
        DIAGNOSTIC.validate(diagnostic.info)
        self.assertEqual(diagnostic.code, code)
        return diagnostic

    def test_positions(self):
        raw = '# 🙂\r\nfn int f int x\r\n\treturn + x true'.encode()
        info = self.error(raw, "E_TYPE").info
        self.assertEqual((info["line"], info["col"]), (3, 13))
        self.assertEqual(raw[info["start"]:info["end"]], b"true")
        text = 'fn str f return "🙂" extra'
        error = self.error(text, "E_SYNTAX")
        self.assertEqual(error.span.col, text.index("extra") + 1)
        self.assertEqual(error.span.start, text.encode().index(b"extra"))
        eof = self.error("fn int f\nreturn + 1\n", "E_SYNTAX").span
        self.assertEqual((eof.line, eof.col, eof.start, eof.end), (3, 1, 20, 20))

    def test_lexical_errors(self):
        for text, code in [(b"\xef\xbb\xbf#x", "E_UTF8"), (b"#\xff", "E_UTF8"),
                           (b"#bad\x00", "E_LEX"), (b"#bad\r", "E_LEX"),
                           ('fn int f return "bad\\b"', "E_LEX"),
                           ("use if.test", "E_LEX"), ("fn int f return 1-2", "E_LEX"),
                           ("fn int main return " + "9" * 8000, "E_RANGE")]:
            with self.subTest(code=code):
                self.error(text, code)

    def test_grammar_and_format(self):
        self.assertEqual(KEYWORDS, {k for k in ops.KEYWORDS if k.isidentifier()})
        examples = [f.read_text() for f in (ROOT / "examples").rglob("*.la")]
        for doc in [ROOT / "README.md", *(ROOT / "docs").glob("*.md")]:
            examples.extend(re.findall(r"^```lamal\n(.*?)^```$", doc.read_text(), re.M | re.S))
        examples.extend([
            'use lib type Point int x y fn res int str f lib.X x return (lib.get x)',
            'fn str f return "a\\n\\t\\"#\\\\" # test',
            'fn opt int x return none int fn bool y return == (x) none int',
            'fn int h # between\n int a # before\nreturn + # inside\n a 1 # after\n',
            'fn int f return (a(b 1)[vec int 1 2])',
            'fn int f return match some 1 some int x x none 0',
        ])
        for source in examples:
            with self.subTest(source=source[:60]):
                self.assertIsNone(syntax(source))
                parsed = tree(source)
                pretty = format_module(parsed)
                GRAMMAR.parse(pretty)
                again = tree(pretty)
                self.assertEqual(shape(parsed), shape(again))
                self.assertEqual(format_module(again), pretty)
                self.assertEqual([t.comments for t in parsed.tokens], [t.comments for t in again.tokens])

    def test_recovery(self):
        parser = Parser(SourceFile("x.la", b"fn int f let int x + 1 return + 2 fn int g return 3"))
        module = parser.module(recover=True)
        self.assertEqual(len(parser.errors), 2)
        self.assertEqual(module.declarations[0].children[1].text, "g")

    def test_depth(self):
        program("fn bool f return " + "not " * 64 + "true")
        self.error("fn bool f return " + "not " * 65 + "true", "E_DEPTH")
        tree("fn " + "opt " * 64 + "int f return 0")
        self.error("fn " + "opt " * 65 + "int f return 0", "E_DEPTH")

    def test_partial(self):
        err = self.error("fn int choose int x y\nreturn if ? x y\n", "E_HOLE")
        self.assertEqual(json.loads(err.json(True)), ["E_HOLE", "fixture.la", 32, 33,
                                                      "bool", [0, {"x": "int", "y": "int"}, []]])
        self.error("fn int f return if ? 1 true", "E_TYPE")
        self.error("fn int f return 1 test ?", "E_LITERAL")
        self.assertEqual(self.error("fn bool f return == ? 1", "E_HOLE").info["exp"], "int")
        linked = self.error("fn bool f return == ? ?", "E_HOLE")
        self.assertEqual(linked.info["related"], [1])
        self.assertIsNone(linked.info["exp"])
        nested = self.error("fn bool f return == if true ? ? 7", "E_HOLE")
        self.assertEqual(nested.info["exp"], "int")
        self.assertNotIn("related", nested.info)

    def test_operator_types(self):
        for op in ops.ARITHMETIC | ops.ORDER | ops.EQUALITY | ops.LOGICAL | {"if"}:
            with self.subTest(op=op):
                result = "int" if op in ops.ARITHMETIC else "bool"
                bad = {"not": "0", "if": "0 false true"}.get(op, "true 0")
                self.error(f"fn {result} f return {op} {bad}", "E_TYPE")

    def test_scope_and_strict_types(self):
        for body, code in [
            ("int x x return x", "E_DUP"), ("bool b return + b 2", "E_TYPE"),
            ("return if false true 1", "E_TYPE"), ("return 0 out result", "E_TYPE"),
            ("return 0 test 1 fails E_IN", "E_ARITY"), ("return 0 test false", "E_TYPE"),
            ("let int a 3 return a out == a result", "E_SCOPE"),
            ("return (unknown)", "E_UNKNOWN"), ("return len 0", "E_TYPE"),
        ]:
            with self.subTest(body=body):
                self.error("fn int f " + body, code)

    def test_spec_cases(self):
        for case in json.loads((ROOT / "spec/cases.json").read_text()):
            with self.subTest(case=case["id"]):
                source = case["source"]
                if case["phase"] in ("lex", "parse"):
                    self.error(source, case["error"])
                    continue
                tree(source)
                if case["since"] > "0.5":
                    continue
                path = Path("fixture.la")
                if case["phase"] != "run":
                    with self.assertRaises(Diagnostic) as ctx:
                        Session().analyze(path, raw=source.encode())
                    self.assertEqual(ctx.exception.code, case["error"])
                    continue
                project = Session().analyze(path, raw=source.encode())
                checked = project.entry("f")
                if "error" in case:
                    with self.assertRaises(Diagnostic) as ctx:
                        execute(checked, case["args"], project.functions)
                    self.assertEqual(ctx.exception.code, case["error"])
                else:
                    self.assertEqual(execute(checked, case["args"], project.functions), case["value"])
