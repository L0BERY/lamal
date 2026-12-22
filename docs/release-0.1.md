# lamal compiler 0.1.0

This local release targets Linux x86-64, including Ubuntu on WSL. Run commands from the [project root](../README.md). Python 3.12+ suffices for analysis and formatting. GCC on PATH is required to build or run native programs and tests. `./bin/lamal --version` prints `lamal 0.1.0`.

## Program example

```lamal
fn int main int x y
in != y 0
assert >= x 0
return div x y
out >= result 0
test 9 2 4
test 1 0 fails E_IN
test -1 1 fails E_ASSERT
test 6 -2 fails E_OUT
```

This is [contracts.la](../examples/scalar/contracts.la). A file can contain one function with any number of parameters. Adjacent parameters share an explicit type annotation. Local names are bound once using `let type name expression`. Even unselected branches and all test constants are checked.

- `int` is a signed 32-bit integer. Operations include `+`, `-`, `*`, `div`, `mod`, `min`, `max`, and integer comparisons. Division truncates toward zero; the remainder has the dividend's sign. Each operation checks for overflow.
- `bool` has values `true` and `false` and operations `not`, `and`, and `or`. Equality and inequality require operands of the same type. `if` checks both branch types but evaluates only the selected branch. `and` and `or` short-circuit.
- Evaluation proceeds left to right. All `let` bindings are evaluated in declaration order. `in` sees only parameters; `out` sees parameters and `result`. Use `assert` for local checks. Checks remain enabled at `-O2`.
- `?` denotes an unfilled expression. `check` reports the first `E_HOLE` with its scope and expected type. Native compilation of such a file is forbidden.

## Commands

```sh
src=examples/scalar/contracts.la
./bin/lamal fmt "$src"
./bin/lamal fmt "$src" --check
./bin/lamal check "$src" --compact
./bin/lamal test "$src" -O2
printf '[9,2]\n' | ./bin/lamal run "$src"
mkdir -p build
./bin/lamal build "$src" --emit ir -o build/contracts.ir
./bin/lamal build "$src" --emit c -o build/contracts.c
./bin/lamal build "$src" -O2 -o build/contracts
printf '[9,2]\n' | ./build/contracts
```

Expect four passing tests and `4` from both program invocations. To test a runtime error, run `printf '[1,0]\n' | ./build/contracts`. It exits with code 3 and writes `E_IN` to stderr.

`fmt` prints formatted source without modifying the file. `fmt --check` exits with 1 on a difference. `check` does not require GCC. `build` and `run` select `main` unless `--entry NAME` is supplied. `test` uses a separate test entry point. GCC receives the `-O0` or `-O2` option. A failed build preserves the previous output. Output may not overwrite a source or its hard link. Symbolic links are unsupported as output paths.

The executable reads one JSON array of scalar arguments through EOF. Use `[]` for no arguments, unquoted `true` and `false` for Booleans, and decimal integer notation for numbers. Invalid input produces `E_INPUT`. stdout contains one JSON value. See the [protocol](protocol.md) for diagnostic formats, byte offsets, and exit codes.

## Migration from the experiment

| Prototype | Version 0.1 |
|---|---|
| `python3 experiment/probe.py file.la -o app` | `./bin/lamal build file.la --entry NAME -o app` |
| `./app 17 0 9` | Pass `[17,0,9]` through stdin |
| `./app --test` | `./bin/lamal test file.la` builds and runs tests separately |
| `E_ARITH` for division by zero | `E_DIV_ZERO` at the operator |
| `E_ARITH` for overflow | `E_OVERFLOW` at the operator |
| `E_ARG` | `E_INPUT` with an argument path when known |
| A local `let` visible in `out` | Move internal checks to `assert` before return |

Reserved words such as `ok` and `err` cannot be used as identifiers. Imports, multiple functions, calls, and composite data can be parsed and formatted. Building them requires later releases. The full `holes` and `fill` interface, contract proofs, and native optimization passes are also later steps.

## Release checks

`./tools/ci.sh` logs tool versions and checks the original experiment, the [annotated cases](../spec/cases.json), documentation, and [compiler tests](../tests). With dependencies installed, run:

```sh
python3 tools/check_spec.py --core --compiler ./bin/lamal --release 0.1
python3 -m unittest discover -s tests -v
```

- Version 0.1 includes 23 pre-execution failures and 16 execution cases out of 61. The `since` field identifies the minimum release. [Model evaluation sets](../bench/README.md) are separate from language tests.
- [Differential tests](../tests/test_differential.py) compare the reference typed-AST interpreter with native programs for 877 input sets at each optimization level. These include 234 original sets, 343 arithmetic checks, and 300 checks of evaluation order, conditions, and contracts.
- Results or diagnostics must match exactly. [IR tests](../tests/test_ir.py) also corrupt branches, types, value IDs, and error exits. Two function snapshots are stored in [tests/golden](../tests/golden).
- Native builds do not use the reference interpreter. The build pipeline passes through the [driver](../src/lamal/driver.py), [type checker](../src/lamal/check.py), [IR](../src/lamal/ir), [C11 generator](../src/lamal/backend/c11.py), and [runtime](../runtime).
