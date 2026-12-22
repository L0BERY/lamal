import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.support import P, ROOT
from tools.check_spec import DIAGNOSTIC


class Driver(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="проверка p ")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.src = self.root / "программа.la"
        self.exe = self.root / "бинарный файл"

    def invoke(self, *args, status=0, data=b"", native=False, gcc=True, compact=False):
        env = os.environ.copy()
        if not gcc:
            env["PATH"] = str(self.root)
        command = [self.exe] if native else [sys.executable, P, *args]
        proc = subprocess.run(command, cwd=self.root, input=data, capture_output=True,
                              timeout=15, env=env)
        self.assertEqual(proc.returncode, status, (command, proc.stderr))
        if not status:
            self.assertEqual(proc.stderr, b"")
        elif proc.stderr and not compact:
            DIAGNOSTIC.validate(json.loads(proc.stderr))
        return proc

    def test_check_without_toolchain(self):
        self.src.write_text("fn int f return 0")
        self.invoke("check", self.src, gcc=False)
        self.src.write_text("fn int f int x\nreturn + x true\n")
        error = self.invoke("check", self.src, status=1)
        self.assertEqual(json.loads(error.stderr)["code"], "E_TYPE")
        error = self.invoke("check", self.src, "--compact", compact=True, status=1)
        self.assertEqual(json.loads(error.stderr), ["E_TYPE", self.src.name, 26, 30, "int", "bool"])

    def test_format(self):
        self.src.write_bytes(b"fn int f int x  return +  ? x # c\r\n")
        self.invoke("fmt", self.src, "--check", status=1)
        pretty = self.invoke("fmt", self.src).stdout
        self.assertEqual(pretty, b"fn int f int x\nreturn + ? x\n# c\n")
        self.src.write_bytes(pretty)
        self.invoke("fmt", self.src, "--check")
        self.assertEqual(json.loads(self.invoke("check", self.src, status=1).stderr)["code"], "E_HOLE")

    def test_json_and_paths(self):
        self.src.write_text("fn int main int x bool enabled return if enabled x 0")
        self.invoke("build", self.src, "-o", self.exe, "-O2")
        self.assertEqual(self.exe.read_bytes()[:4], b"\x7fELF")
        self.assertEqual(self.invoke(native=True, data=b" \r\n[-2147483648, true]\t",
                                     gcc=False).stdout, b"-2147483648\n")
        for bad in (b"", b"[]", b"[1]", b"[-0,true]", b"[+1,true]", b"[01,false]",
                    b"[0,1]", b"[1,true,2]", b"[true,false]", b"[4.0,true]",
                    b"[0,true]x", b"[0,true][]", b"[3,null]", b"[0,true]\x00",
                    b"[\xff,true]", b"[0,True]", b"[1e2,false]", b"[2147483648,false]",
                    b"[-2147483649,true]", b"[" + b"9"*10000 + b",true]"):
            with self.subTest(data=bad[:40]):
                proc = self.invoke(native=True, data=bad, status=3)
                self.assertEqual(proc.stdout, b"")
                self.assertEqual(json.loads(proc.stderr)["code"], "E_INPUT")

    def test_number_error_paths(self):
        self.src.write_text("type R int n bool b fn int main int x y vec int xs R row return x")
        for opt in ("-O0", "-O2"):
            self.invoke("build", self.src, "-o", self.exe, opt)
            for data, path in [(b'[1.2,0,[],{"n":0,"b":true}]', "/0"),
                               (b'[0,1e3,[],{"n":0,"b":true}]', "/1"),
                               (b'[0,0,[1,2E-3],{"n":0,"b":true}]', "/2/1"),
                               (b'[0,0,[],{"n":3.0,"b":true}]', "/3/n"),
                               (b'[0,0,[],{"b":true,"n":3.0}]', "/3/n")]:
                with self.subTest(opt=opt, data=data):
                    err = self.invoke(native=True, data=data, status=3).stderr
                    self.assertEqual(json.loads(err)["path"], path)

    @unittest.skipUnless(Path("/dev/full").exists(), "requires /dev/full")
    def test_compiler_output_errors(self):
        self.src.write_text("fn int main return ?")
        with open("/dev/full", "wb") as stream:
            for cmd in ("fmt", "interface", "holes", "fill"):
                with self.subTest(cmd=cmd):
                    args = ["--hole", "0"] if cmd == "fill" else []
                    proc = subprocess.run([P, cmd, self.src, *args], input=b"1",
                                          stdout=stream, stderr=subprocess.PIPE, timeout=10)
                    self.assertEqual(proc.returncode, 70)
                    self.assertEqual(json.loads(proc.stderr)["code"], "E_IO")
            # Force an intermediate write before the final flush.
            self.src.write_text("\n".join(f"fn int draft{i} return ?" for i in range(1000)))
            proc = subprocess.run([P, "holes", self.src], stdout=stream,
                                  stderr=subprocess.PIPE, timeout=10)
            self.assertEqual(proc.returncode, 70)
            self.assertEqual(json.loads(proc.stderr)["code"], "E_IO")

    def test_no_args(self):
        self.src.write_text("fn bool main return true")
        self.assertEqual(self.invoke("run", self.src, data=b"[]").stdout, b"true\n")
        self.assertEqual(self.invoke("test", self.src).stdout, b'{"passed":0,"failed":0}\n')

    def test_exact_filename(self):
        self.src = self.root / 'имя"??!\\name.la'
        self.src.write_text("fn int main return div 2 0")
        diag = json.loads(self.invoke("run", self.src, data=b"[]", status=3).stderr)
        self.assertEqual(diag["file"], self.src.name)
        self.assertEqual(diag["code"], "E_DIV_ZERO")

    def test_examples(self):
        for folder in ("core", "scalar"):
            for source in (ROOT / "examples" / folder).glob("*.la"):
                for opt in ("-O0", "-O2"):
                    summary = json.loads(self.invoke("test", source, opt).stdout)
                    self.assertEqual(summary, {"passed": source.read_text().count("\ntest "), "failed": 0})

    def test_failed_test(self):
        self.src.write_text("fn bool main int a in >= a 0 return == a 3 "
                            "test -1 fails E_IN test 1 true test 3 false")
        result = self.invoke("test", self.src, status=2)
        self.assertEqual(json.loads(result.stdout), {"passed": 1, "failed": 1})
        problem = json.loads(result.stderr)
        self.assertEqual(problem["exp"], {"value": True})
        self.assertEqual(problem["got"], {"value": False})
        self.src.write_text("fn int f return div 2 0 test fails E_IN")
        problem = json.loads(self.invoke("test", self.src, status=2).stderr)
        self.assertEqual(problem["got"], {"error": "E_DIV_ZERO"})

    def test_atomic_output(self):
        self.src.write_text("fn int main return 3")
        self.exe.write_bytes(b"keep")
        failed = self.invoke("build", self.src, "-o", self.exe, gcc=False, status=70)
        self.assertEqual(json.loads(failed.stderr)["code"], "E_BACKEND")
        self.assertEqual(self.exe.read_bytes(), b"keep")
        link = self.root / "link.la"
        link.symlink_to(self.src)
        hard = self.root / "hard"
        os.link(self.src, hard)
        for out in (link, hard, self.src):
            self.invoke("build", self.src, "--emit", "c", "-o", out, status=70)
            self.assertEqual(self.src.read_text(), "fn int main return 3")
        self.src.write_text("fn int main return true")
        self.invoke("build", self.src, "-o", self.exe, status=1)
        self.assertEqual(self.exe.read_bytes(), b"keep")

    def test_emit(self):
        self.src.write_text("fn int f int x return div x -1")
        self.invoke("build", self.src, "-o", self.exe, status=1)
        for kind in ("c", "ir"):
            path = self.root / f"code.{kind}"
            self.invoke("build", self.src, "--entry", "f", "--emit", kind, "-o", path, gcc=False)
            self.assertIn("E_OVERFLOW", path.read_text())
        subprocess.run(["gcc", "-std=c11", "-pedantic-errors", self.root / "code.c",
                        "-o", self.exe], check=True)
        self.assertEqual(self.invoke(native=True, data=b"[42]").stdout, b"-42\n")

    def test_usage(self):
        self.assertEqual(json.loads(self.invoke("check", status=64).stderr)["code"], "E_USAGE")
        self.assertEqual(json.loads(self.invoke("check", self.src, status=70).stderr)["code"], "E_IO")

    def test_existing_unrelated_source_is_protected(self):
        self.src.write_text("fn int main return 3")
        other = self.root / "other.la"
        original = b"fn int twice int a return + a a"
        for flags in ((), ("--emit", "ir"), ("--emit", "c")):
            with self.subTest(flags=flags):
                other.write_bytes(original)
                proc = self.invoke("build", self.src, *flags, "-o", other, status=70)
                self.assertEqual(json.loads(proc.stderr)["code"], "E_IO")
                self.assertEqual(other.read_bytes(), original)

    @unittest.skipUnless(Path("/dev/full").exists(), "requires /dev/full")
    def test_native_io_errors(self):
        self.src.write_text("fn int main return 1 test 1")
        self.invoke("build", self.src, "-o", self.exe)
        with open("/dev/full", "wb") as stream:
            for cmd in ([self.exe], [P, "test", self.src]):
                proc = subprocess.run(cmd, input=b"[]", stdout=stream, stderr=subprocess.PIPE,
                                      timeout=15)
                self.assertEqual(proc.returncode, 70)
                self.assertEqual(json.loads(proc.stderr)["code"], "E_IO")
        fd = os.open(self.root, os.O_RDONLY)
        try:
            proc = subprocess.run([self.exe], stdin=fd, capture_output=True, timeout=5)
        finally:
            os.close(fd)
        self.assertEqual(proc.returncode, 70)
        self.assertEqual(json.loads(proc.stderr)["code"], "E_IO")
