# Code generation benchmark

[tasks.json](tasks.json) is frozen for version 0.1 before model measurements. These six tasks are separate from the compiler conformance corpus. They cover generation, expression filling, result prediction, and logic repair.

Provide only `task`, `prompt`, `goal`, and `inputs` when present. Keep `checks` and `expected` with the evaluator. Each `checks` pair contains arguments followed by the expected value or failure code. JSON comparison must distinguish `true` from `1`.

Blind evaluation requires additional private tasks. The [comparison methodology](../docs/compiler.md) is described in step 12.

## Version 0.2 prefix experiment

[prefix.py](prefix.py) replays 30 fixed expressions in two contexts expecting `int` or `bool`. The control result is obtained through normal `fill`. Of 60 variants, 15 passed full validation. This measures syntactic and type validity. For example, `div 4 0` is well typed but fails at runtime.

The first filter checks syntax, visible names, and arity. The second also substitutes holes for unfinished operands and checks type constraints. For partial tokens, it checks possible completions. An early rejection must occur strictly before the final piece. The experiment fails if it rejects any valid prefix in the corpus.

```sh
python3 bench/prefix.py
# Optional, when tiktoken is installed
python3 bench/prefix.py --encoding o200k_base
```

| Unit | Early rejection by syntax | With types | Remaining pieces after rejection, syntax / types |
|---|---|---|---|
| Byte | 6 of 45 | 39 of 45 | 28 / 259 |
| o200k_base token | 4 of 45 | 31 of 45 | 10 / 90 |

The second run used tiktoken 0.14.0. Remaining-piece counts sum the unread suffix lengths of invalid expressions. This is a replay of known answers in an ASCII scalar subset without comments. It does not measure model generation, retry cost, latency, or actual token savings.

## Native execution

[The benchmark](native.py) compares a raw lamal graph compiled by GCC at `-O2`, the full lamal `-O2` pipeline, and an equivalent [Rust implementation](native/reference.rs) compiled with `-C opt-level=3 -C overflow-checks=yes` when `rustc` is on PATH.

```sh
python3 bench/native.py --runs 11 --count 20000000
```

The runner changes the seed between runs, shuffles the order with a fixed random seed, checks exact stdout and discards one warm-up run. Each sample includes process startup and JSON input/output for one valid pair of integers. Compilation is outside the timer. The Rust reader handles the benchmark input format only.

A local x86-64 WSL2 run with lamal 0.4.0, GCC 15.2.0 and rustc 1.93.1 produced these median times for 20 million steps.

| Kernel | Raw IR + GCC | lamal -O2 | Rust |
|---|---:|---:|---:|
| [Conditional step](native/loop.la) | 294.355 ms | 10.196 ms | 12.558 ms |
| [Multiply, add and remainder](native/remainder.la) | 353.125 ms | 68.674 ms | 54.061 ms |

Both loops spend most of their time in scalar callbacks. The direct leaf call path avoids clearing a managed frame on every step. Results depend on the machine, compiler and workload. These two examples say little about recursion, strings, allocation-heavy collections or large JSON inputs. Measure those separately before making broad performance claims.
