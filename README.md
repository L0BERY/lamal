# lamal

**lamal 0.5.0-dev** is a compiled language for program generation and local repair by language models. Write pure functions in `.la` files, specify contracts, and compile to native Linux executables. The [compiler](bin/lamal) includes typed holes, checked substitutions, a contract verifier for scalar and composite values and an optimizing SSA pipeline.

The current development build adds [composite proofs](docs/protocol.md#5-formal-verification) and [native collection optimizations](bench/README.md#collections). See the [0.4 release guide](docs/release-0.4.md) for migration from `.p`, proof limits and optimization rules. Rename all source files in a project together. Imports keep the same names.

## Quick start

On Ubuntu or WSL, run the following from the project root. Python 3.12+ and GCC are required. Normal builds use the Python standard library. The resulting binary only needs a compatible system C library.

```sh
./bin/lamal --version
./bin/lamal check examples/v1/order.la
./bin/lamal test examples/v1/order.la
mkdir -p build
./bin/lamal build examples/v1/order.la -O2 -o build/order
printf '%s\n' '[[{"price":9,"count":3},{"price":5,"count":1}],50]' | ./build/order
```

On success, `check` prints nothing. The `test` command runs 8 tests from two modules. The last command prints `18`, the budget remaining after buying three items at 9 each and one at 5. Arguments are passed as a **JSON array through stdin**. The default entry point is `main`. Use `--entry` to select another function in the root file.

## Verifying contracts

Install the optional solver once, then verify a standalone function or an application with a local library. See the [installation notes](docs/release-0.4.md#prove-a-contract) if your system lacks `ensurepip`.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r tools/verify-requirements.txt
./bin/lamal verify examples/core/clamp.la
./bin/lamal verify examples/library/main.la
./bin/lamal verify examples/verification/composite.la
mkdir -p build
./bin/lamal build examples/library/main.la -O2 --report -o build/percent
```

A successful proof covers all valid inputs within the supported profile. For loops that need finite expansion, `verify` must establish that all reachable iterations fit the bound. `verify` reports a status per function. It replays counterexamples in the reference interpreter. Runtime contracts remain enabled at both optimization levels. The [library example](docs/libraries.md) also explains the proposed package design.

## Filling an expression

```sh
./bin/lamal interface examples/editor/choose.la
./bin/lamal holes examples/editor/choose.la --compact
mkdir -p build
printf '> x y\n' | ./bin/lamal fill examples/editor/choose.la --hole 0 > build/choose.la
./bin/lamal test build/choose.la
```

The original file remains unchanged. The checked version is written to stdout. Save it to a separate file. If it has imports, the file must be located alongside its dependencies.

## Scalar function example

```lamal
fn int clamp int x lo hi
in <= lo hi
return min hi max lo x
out == result if < x lo lo if > x hi hi x
test -2 0 9 0
test 5 0 9 5
test 15 0 9 9
test 4 3 3 3
```

The function clamps `x` to the interval from `lo` to `hi`. The precondition excludes inverted intervals. The postcondition checks the exact result in all three cases. With the signature, contracts, and tests already supplied, the model only needs to write `min hi max lo x`.

## Project map

| Material | Contents |
|---|---|
| [Guide 0.4](docs/release-0.4.md) | Formal verification, optimization, migration and build reports |
| [Libraries](docs/libraries.md) | Local modules today and the proposed package system |
| [Collection benchmark](bench/README.md#collections) | Native execution and JSON round trips against Rust and lamal 0.4.0 |
| [Native benchmark](bench/README.md#native-execution) | Reproducible measurements with GCC and Rust |
| [Guide 0.3](docs/release-0.3.md) | Composite values, collections, JSON validation, and memory management |
| [Guide 0.2](docs/release-0.2.md) | Modules, calls, contracts, local generation, and tests |
| [Guide 0.1](docs/release-0.1.md) | Scalar core and migration from the experiment |
| [Language specification](docs/language.md) | Syntax, types, visibility, evaluation order, contracts, modules, and determinism |
| [Compiler interface](docs/protocol.md) | Commands, I/O, diagnostics, holes, and formal verification |
| [Implementation plan](docs/compiler.md) | Architecture, 14 steps to 1.0, readiness criteria, and the first iteration |
| [Lark grammar](spec/language.lark) | Parsable description of program structure |
| [Diagnostic schema](spec/diagnostic.schema.json) | Required fields and valid combinations of codes and phases |
| [Test corpus](spec/cases.json) | 31 static rejection cases and 30 execution cases with expected results |
| [Core examples](examples/core) | Compatible with the prototype and the new version |
| [Examples 0.1](examples/scalar) | Safe division, contract checks, and error ordering |
| [Modules](examples/modules) and [templates](examples/editor) | Version 0.2 compiler and editor examples |
| [Specification examples](examples/v1) | Programs with modules, collections, variants, ranges, and recursion |
| [Original experiment](experiment/README.md) | GCC compilation and program size measurements with four tokenizers |

## Checking the implementation

The [CI script](tools/ci.sh) runs prototype tests, documentation checks, 61 specification cases, compiler tests, memory checks, [exhaustive proof comparisons](tools/check_proofs.py), native test runs, and the prefix experiment. GCC must support AddressSanitizer and UndefinedBehaviorSanitizer. If Lark, jsonschema or Z3 are missing, the script installs the test dependencies with pip into a temporary directory.

```sh
./tools/ci.sh
```

The [implementation plan](docs/compiler.md) tracks the remaining work toward 1.0.

## Measuring success

We compare total tokens per solved task, first-attempt correctness, time, and code comprehension. The original measurements covered the length of 12 short programs. Assessing the language's benefit for code generation requires a separate model experiment, described in step 12 of the plan.
