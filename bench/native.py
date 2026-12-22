"""Measure checked native loops. Include process startup and I/O, exclude compilation."""
import argparse
import json
from pathlib import Path
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from lamal import __version__
from lamal.backend.c11 import emit_graph
from lamal.driver import compile_c
from lamal.ir.lower import lower_project
from lamal.modules import Session


def benchmark(folder, case, count, runs):
    source = ROOT / "bench/native" / (case + ".la")
    project = Session().analyze(source)
    raw = lower_project(project)
    binaries = {"gcc_only": folder / "base", "lamal": folder / "fast"}
    compile_c(emit_graph(raw, project.entry("main").qualified), binaries["gcc_only"], "2")
    subprocess.run([ROOT / "bin/lamal", "build", source, "-O2", "-o", binaries["lamal"]], check=True)
    if shutil.which("rustc"):
        binaries["rust"] = folder / "rust"
        subprocess.run(["rustc", ROOT / "bench/native/reference.rs", "--cfg", case + "_case",
                        "-C", "opt-level=3", "-C", "overflow-checks=yes", "-o", binaries["rust"]],
                       check=True)
    samples = {k: [] for k in binaries}
    rng = random.Random(40)
    for i in range(runs + 1):
        order = list(binaries)
        rng.shuffle(order)
        data = f"[{count},{rng.randrange(65521)}]\n".encode()
        outputs = {}
        for name in order:
            start = perf_counter_ns()
            p = subprocess.run([binaries[name]], input=data, capture_output=True,
                               check=True, timeout=60)
            elapsed = (perf_counter_ns() - start) / 1e6
            if i:
                samples[name].append(elapsed)
            outputs[name] = p.stdout
        if len(set(outputs.values())) != 1:
            raise ValueError(f"{case}: output mismatch {outputs}")
    return {k: round(statistics.median(v), 3) for k, v in samples.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=10000000)
    parser.add_argument("--runs", type=int, default=9)
    args = parser.parse_args()
    if not 1 <= args.count <= 2147483647 or args.runs < 1:
        parser.error("use a positive int32 count and at least one measured run")
    report = {"lamal": __version__, "platform": platform.platform(), "iterations": args.count,
              "runs": args.runs, "gcc": subprocess.check_output(["gcc", "-dumpfullversion"], text=True).strip()}
    if shutil.which("rustc"):
        report["rustc"] = subprocess.check_output(["rustc", "--version"], text=True).strip()
    with tempfile.TemporaryDirectory() as work:
        report["median_ms"] = {name: benchmark(Path(work), name, args.count, args.runs)
                               for name in ("loop", "remainder")}
    print(json.dumps(report, indent=2))
