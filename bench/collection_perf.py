"""Measure checked native collection operations and complete JSON round trips."""
import argparse
import json
from pathlib import Path
import platform
import random
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "bench/collections"
COMPILER = ROOT / "bin/lamal"


def version(*args):
    return subprocess.check_output(args, text=True).strip()


def compile_lamal(compiler, source, exe):
    code = exe.with_suffix(".c")
    subprocess.run([compiler, "build", source, "-O2", "--emit", "c", "-o", code], check=True)
    main = "int main(void) {"
    text = code.read_text()
    if text.count(main) != 1:
        raise ValueError(f"{compiler}: cannot find native entry point")
    text = text.replace(main, (CASES / "timer.h").read_text() + main)
    code.write_text(text)
    subprocess.run(["gcc", "-std=c11", "-D_POSIX_C_SOURCE=200809L", "-O2", code, "-o", exe],
                   check=True)


def measure(work, case, opts, data, expected):
    binaries = {"lamal": work / "lamal", "rust": work / "rust"}
    source = CASES / (case + ".la")
    compile_lamal(COMPILER, source, binaries["lamal"])
    if opts.baseline:
        binaries["baseline"] = work / "baseline"
        compile_lamal(opts.baseline, source, binaries["baseline"])
    subprocess.run(["rustc", CASES / "reference.rs", "--cfg", case, "-C", "opt-level=3",
                    "-C", "overflow-checks=yes", "-o", binaries["rust"]], check=True)
    rng = random.Random(404)
    samples = {key: {k: [] for k in binaries} for key in ("compute", "end_to_end")}
    for i in range(opts.runs + 1):
        order = list(binaries)
        rng.shuffle(order)
        for key in order:
            start = perf_counter_ns()
            p = subprocess.run([binaries[key]], input=data, capture_output=True, timeout=60, check=True)
            total = perf_counter_ns() - start
            if p.stdout != f"{expected}\n".encode():
                raise ValueError(f"{case} {key}: {p.stdout!r} != {expected}")
            if i:
                samples["compute"][key].append(int(p.stderr) / 1e6)
                samples["end_to_end"][key].append(total / 1e6)
    return {part: {name: round(median(ms), 4) for name, ms in rows.items()}
            for part, rows in samples.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="path to a second bin/lamal checkout")
    parser.add_argument("--count", type=int, default=500000)
    parser.add_argument("--runs", type=int, default=11)
    opts = parser.parse_args()
    if not 1 <= opts.count <= 700000 or opts.runs < 1:
        parser.error("use 1..700000 elements and at least one measured run")
    rng = random.Random(405)
    xs = [rng.randint(-1000, 1000) for _ in range(opts.count)]
    data = json.dumps([xs], separators=(",", ":")).encode() + b"\n"
    answers = {"sum": sum(xs), "map_filter": sum(max(0, v * 3 + 1) for v in xs),
               "filter_fold": sum(v for v in xs if v > 0), "sort": sorted(xs)[len(xs) // 2]}
    wide = [rng.randint(-2147483648, 2147483647) for _ in xs]
    wide_data = json.dumps([wide], separators=(",", ":")).encode() + b"\n"
    report = {"platform": platform.platform(), "count": opts.count, "runs": opts.runs,
              "gcc": version("gcc", "-dumpfullversion"), "rustc": version("rustc", "--version"),
              "lamal": version(COMPILER, "--version")}
    if opts.baseline:
        report["baseline"] = version(opts.baseline, "--version")
    with tempfile.TemporaryDirectory() as work:
        report["median_ms"] = {k: measure(Path(work), k, opts, data, v) for k, v in answers.items()}
        report["median_ms"]["sort_wide"] = measure(
            Path(work), "sort", opts, wide_data, sorted(wide)[len(wide) // 2])
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
