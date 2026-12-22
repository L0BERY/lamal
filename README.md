# A compiled language for code generation by language models

**Version 0.3.1** compiles .p programs into native Linux executables. The [compiler](bin/p) supports all types in the draft specification, including records, variants, Unicode strings, vectors, and arrays. Functions have contracts and built-in tests. Typed holes and checked substitutions support local code generation.

[Patch 0.3.1](docs/release-0.3.md) improves type inference for nested holes, protects existing source files during builds, and reports the path to invalid JSON values. The language syntax and protocol version are unchanged.

## Quick start

On Ubuntu or WSL, run the following from the project root. Python 3.12+ and GCC are required. The compiler uses the Python standard library. The resulting binary only needs a compatible system C library.

```sh
./bin/p --version
./bin/p check examples/v1/order.p
./bin/p test examples/v1/order.p
mkdir -p build
./bin/p build examples/v1/order.p -O2 -o build/order
printf '%s\n' '[[{"price":9,"count":3},{"price":5,"count":1}],50]' | ./build/order
```

On success, `check` prints nothing. The `test` command runs 8 tests from two modules. The last command prints `18`, the budget remaining after buying three items at 9 each and one at 5. Arguments are passed as a **JSON array through stdin**. The default entry point is `main`. Use `--entry` to select another function in the root file.

## Filling an expression

```sh
./bin/p interface examples/editor/choose.p
./bin/p holes examples/editor/choose.p --compact
mkdir -p build
printf '> x y\n' | ./bin/p fill examples/editor/choose.p --hole 0 > build/choose.p
./bin/p test build/choose.p
```

The original file remains unchanged. The checked version is written to stdout. Save it to a separate file. If it has imports, the file must be located alongside its dependencies.

## Scalar function example

```p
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

The [CI script](tools/ci.sh) runs prototype tests, documentation checks, 61 specification cases, compiler tests, memory checks, native test runs, and the prefix experiment. GCC must support AddressSanitizer and UndefinedBehaviorSanitizer. If Lark and jsonschema are missing, the script installs them with pip into a temporary directory.

```sh
./tools/ci.sh
```

Contracts are checked at runtime. Formal contract proofs and native IR optimizations are part of the [0.4 plan](docs/compiler.md).

## Measuring success

We compare total tokens per solved task, first-attempt correctness, time, and code comprehension. The original measurements covered the length of 12 short programs. Assessing the language's benefit for code generation requires a separate model experiment, described in step 12 of the plan.
