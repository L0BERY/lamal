"""Command-line driver. Native artifacts are published only after a successful link."""
import argparse
import json
import os
import platform
from pathlib import Path
import subprocess
import sys
import tempfile

from . import __version__
from .backend.c11 import emit_graph
from .editor import batch, contexts, fill
from .diagnostics import Diagnostic
from .format import format_module
from .ir import dump
from .ir.lower import lower_project
from .ir.optimize import PASSES, optimize
from .modules import Session
from .ir.verify import InvalidIR
from .parser import parse
from .source import SourceFile


class CLI(argparse.ArgumentParser):
    def error(self, message):
        raise Diagnostic("E_USAGE", reason=message)


def arguments(argv):
    cli = CLI(prog="lamal", description="Native lamal compiler", allow_abbrev=False)
    cli.add_argument("--version", action="version", version=f"lamal {__version__}")
    commands = cli.add_subparsers(dest="command", required=True)
    for name in ("check", "fmt", "build", "run", "test", "interface", "holes", "fill", "verify"):
        cmd = commands.add_parser(name, allow_abbrev=False)
        cmd.add_argument("source", type=Path, metavar="FILE")
        if name in {"check", "fill"}:
            cmd.add_argument("--compact", action="store_true")
        if name == "holes":
            view = cmd.add_mutually_exclusive_group()
            view.add_argument("--compact", action="store_true")
            view.add_argument("--context", action="store_true")
        if name == "fill":
            mode = cmd.add_mutually_exclusive_group(required=True)
            mode.add_argument("--hole", type=int)
            mode.add_argument("--batch", action="store_true")
        if name == "verify":
            cmd.add_argument("--timeout-ms", type=int, default=3000)
        if name == "fmt":
            cmd.add_argument("--check", action="store_true")
        if name in {"build", "run"}:
            cmd.add_argument("--entry", default="main")
        if name in {"build", "run", "test"}:
            cmd.add_argument("-O", choices=("0", "2"), default="0")
        if name == "build":
            cmd.add_argument("--report", action="store_true", help="print build metadata as JSON")
            cmd.add_argument("--emit", choices=("c", "ir"))
            cmd.add_argument("-o", required=True, type=Path, metavar="PATH")
    return cli.parse_args(argv)


def compile_c(code: str, output: Path, opt: str):
    try:
        proc = subprocess.run(["gcc", "-std=c11", f"-O{opt}", "-x", "c", "-", "-o",
                               str(output.absolute())], input=code.encode(),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        raise Diagnostic("E_BACKEND", reason=str(exc)) from exc
    if proc.returncode:
        reason = proc.stderr.decode("utf-8", "replace")[:600]
        raise Diagnostic("E_BACKEND", reason=reason or f"gcc exit {proc.returncode}")


def statistics(functions):
    blocks = [b for fn in functions.values() for b in fn.blocks]
    return {"blocks": len(blocks), "instructions": sum(len(b.instructions) for b in blocks)}


def build_report(options, entry, before, functions):
    def gcc(flag):
        try:
            return subprocess.check_output(["gcc", flag], text=True, stderr=subprocess.PIPE).strip()
        except (OSError, subprocess.CalledProcessError) as exc:
            raise Diagnostic("E_BACKEND", reason=str(exc)) from exc

    native = not options.emit
    return {"v": 1, "compiler": "lamal", "version": __version__, "entry": entry,
            "artifact": options.emit or "native", "optimization": "-O" + options.O,
            "passes": [p.__name__ for p in PASSES] if options.O == "2" else [],
            "target": gcc("-dumpmachine") if native else None,
            "gcc": gcc("-dumpfullversion") if native else None,
            "flags": ["-std=c11", "-O" + options.O] if native else [],
            "python": platform.python_version(), "before": before, "after": statistics(functions)}


def build(options, project, functions, entry):
    dest = options.o
    if dest.exists():
        if dest.suffix in {".la", ".p"} or any(dest.samefile(u.path) for u in project.units.values()):
            raise Diagnostic("E_IO", reason="output would overwrite a source file")
    if dest.is_symlink() or (dest.exists() and not dest.is_file()):
        raise Diagnostic("E_IO", reason="output must be a regular file")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        artifact = Path(tmp) / "output"
        if options.emit:
            text = ("\n".join(map(dump, functions.values())) if options.emit == "ir"
                    else emit_graph(functions, entry, fast=options.O == "2"))
            artifact.write_text(text, encoding="utf-8")
        else:
            compile_c(emit_graph(functions, entry, fast=options.O == "2"), artifact, options.O)
        os.replace(artifact, dest)


def output(obj):
    print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def dispatch(options):
    if options.source.suffix != ".la":
        raise Diagnostic("E_USAGE", reason="lamal source files must use .la")
    if options.command == "fmt":
        source = SourceFile.read(options.source)
        module = parse(source)
        text = format_module(module).encode("utf-8")
        if options.check:
            return int(text != source.raw)
        sys.stdout.buffer.write(text)
        return 0
    session = Session()
    project = session.analyze(options.source, partial=options.command in {"holes", "fill", "interface"})
    if options.command == "check":
        return 0
    if options.command == "verify":
        from .verify import verify_function
        if not 1 <= options.timeout_ms <= 2**31 - 1:
            raise Diagnostic("E_USAGE", reason="--timeout-ms must be in 1..2147483647")
        status = 0
        for name, fn in project.functions.items():
            result = verify_function(fn, project.functions, timeout_ms=options.timeout_ms)
            output(result.summary(name))
            if result.diagnostic:
                print(result.diagnostic.json(), file=sys.stderr)
                status = 4
        return status
    if options.command == "interface":
        output(project.root.interface())
        return 0
    if options.command == "holes":
        if options.context:
            for item in contexts(project):
                output(item)
        else:
            for problem in project.holes:
                print(problem.json(options.compact))
        return 0
    if options.command == "fill":
        data = sys.stdin.buffer.read()
        patches = batch(data) if options.batch else {options.hole: data}
        sys.stdout.buffer.write(fill(session, project, patches).root.source.raw)
        return 0

    entry = None if options.command == "test" else project.entry(options.entry).qualified
    functions = lower_project(project)
    before = statistics(functions) if getattr(options, "report", False) else None
    if options.O == "2":
        functions = optimize(functions)
    if options.command == "build":
        report = build_report(options, entry, before, functions) if options.report else None
        build(options, project, functions, entry)
        if report:
            output(report)
        return 0

    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "program"
        tests = None
        if options.command == "test":
            tests = [(name, test) for name, f in project.functions.items() for test in f.tests]
        compile_c(emit_graph(functions, entry, tests, fast=options.O == "2"), exe, options.O)
        status = subprocess.run([exe]).returncode
        if status < 0:
            raise Diagnostic("E_RESOURCE", reason=f"signal {-status}")
        return status


def flush_output():
    try:
        sys.stdout.flush()
    except OSError:
        # Avoid a second failed flush at shutdown (Python exit code 120).
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
        raise


def main(argv=None):
    options = None
    try:
        try:
            options = arguments(argv)
            return dispatch(options)
        finally:
            flush_output()
    except Diagnostic as exc:
        error = exc
    except OSError as exc:
        error = Diagnostic("E_IO", reason=str(exc))
    except MemoryError:
        error = Diagnostic("E_RESOURCE")
    except InvalidIR as exc:
        error = Diagnostic("E_INTERNAL", reason=str(exc))
    print(error.json(getattr(options, "compact", False)), file=sys.stderr)
    return error.status
