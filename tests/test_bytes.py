"""Packed bytes stay distinct from strings and ordinary u8 containers."""
import json
import subprocess

from tests.test_modules import ProjectTest, cli
from lamal.diagnostics import Diagnostic
from lamal.reference import execute
from lamal.verify import verify_function


class Bytes(ProjectTest):
    def test_literal_and_conversions(self):
        src = self.write("binary", """
            fn bytes main bytes raw
            let bytes data push concat bytes "00ff" raw u8 128
            assert == bytes to_vec data data
            assert == len data + len raw 3
            assert == at data 0 some u8 0
            assert == at data -1 none u8
            assert == at data len data none u8
            return data
            test bytes "" bytes "00ff80"
            test bytes "0001ff" bytes "00ff0001ff80"
            fn bytes fixed array 2 u8 xs return bytes xs
            fn vec u8 unpack bytes raw return to_vec raw
        """)
        self.compare(src, "main", [([xs], [0, 255, *xs, 128])
                                   for xs in ([], [0], [255, 0, 128], list(range(256))*10)])
        self.compare(src, "fixed", [([[0, 255]], [0, 255])])
        self.compare(src, "unpack", [([[]], []), ([[1, 0, 255]], [1, 0, 255])])
        for opt in ("-O0", "-O2"):
            self.assertEqual(json.loads(cli("test", src, opt).stdout)["passed"], 2)

    def test_nested_json_paths(self):
        src = self.write("packet", """
            type Packet bytes data opt bytes tail
            fn Packet main Packet p return p
        """)
        row = {"data": [255, 0], "tail": {"some": [0, 1, 2]}}
        project = self.compare(src, "main", [([row], row)])
        exe = self.directory / "run"
        for opt in ("-O0", "-O2"):
            cli("build", src, opt, "-o", exe)
            for bad in (-1, 256, True, 0.1, None, "01"):
                args = [{"tail": {"some": [0, bad]}, "data": []}]
                run = subprocess.run([exe], input=json.dumps(args).encode(), timeout=5,
                                     capture_output=True)
                self.assertEqual((run.returncode, run.stdout), (3, b""))
                self.assertEqual(json.loads(run.stderr)["path"], "/0/tail/some/1")
                with self.assertRaises(Diagnostic) as ctx:
                    execute(project.entry("main"), args)
                self.assertEqual(ctx.exception.info["path"], "/0/tail/some/1")

    def test_type_errors_and_holes(self):
        for text in ("0", "AA", "gg", "01 0", "я", "0x00"):
            self.error(f'fn bytes main return bytes "{text}"', "E_LITERAL")
        for body in ('"00"', '[vec u8]', 'bytes [vec int 1]', 'concat bytes "" "00"',
                     'push bytes "" 0', 'bytes true'):
            self.error("fn bytes main return " + body, "E_TYPE")
        src = self.write("draft", "fn bytes main bytes b return push concat ? b ?")
        holes = [json.loads(line) for line in cli("holes", src).stdout.splitlines()]
        self.assertEqual([x["exp"] for x in holes], ["bytes", "u8"])
        src.write_text("fn bool f return == at concat ? ? 0 some u8 1")
        holes = [json.loads(line) for line in cli("holes", src).stdout.splitlines()]
        self.assertEqual([x["exp"] for x in holes], [None, None])
        self.assertEqual([x["related"] for x in holes], [[1], [0]])

    def test_proofs_and_witnesses(self):
        for text, status in [
            ("bytes main bytes b return bytes to_vec b out == result b", "proved"),
            ('bytes main return bytes "00ff" out == at result 1 some u8 255', "proved"),
            ("bytes main bytes b in < len b 100 return push b u8 0 out == at result len b some u8 0", "proved"),
            ('bytes main bytes b in == len b 2 return b out == result bytes "0000"', "counterexample"),
        ]:
            with self.subTest(text=text):
                src = self.write("proof", "fn " + text)
                project = self.session.analyze(src)
                result = verify_function(project.entry("main"), project.functions)
                self.assertEqual(result.status, status, result.summary("main"))
                if status == "counterexample":
                    self.compare(src, "main", [(result.diagnostic.info["args"], "E_OUT")])
