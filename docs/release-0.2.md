# lamal compiler 0.2.0

This release implements steps 6 and 7 of the [compiler plan](compiler.md). It retains the commands and scalar operations of [0.1](release-0.1.md). Run from the project root on Ubuntu or WSL with Python 3.12+ and GCC. The compiler uses the Python standard library. Native programs run without Python.

## Multiple modules

```lamal
use parity
use arithmetic

fn int main int x
in >= x 0
return if (parity.even x) (arithmetic.twice x) x
out >= result x
test 0 0
test 7 7
test 8 16
test -1 fails E_IN
```

[main.la](../examples/modules/main.la) doubles even numbers. [parity.la](../examples/modules/parity.la) determines parity through mutual recursion and calls a function from [arithmetic.la](../examples/modules/arithmetic.la). The files are in the same directory.

```sh
./bin/lamal check examples/modules/main.la
./bin/lamal interface examples/modules/parity.la
./bin/lamal test examples/modules/main.la
mkdir -p build
./bin/lamal build examples/modules/main.la -O2 -o build/modules
printf '[8]\n' | ./build/modules
printf '[5]\n' | ./bin/lamal run examples/v1/recursive.la --entry fact
```

The graph contains 12 tests. The last two commands return `16` and `120`. The native executable contains code from all modules. To call a function from a dependency directly, pass that module's file as the root and select its local name with `--entry`.

- Each `use name` exposes qualified calls such as `(name.function arguments)`. Within a file, use `(function arguments)`. A zero-argument call is written `(function)`. All functions are visible to direct importers.
- Modules are checked depth first in import order, dependencies first. A shared dependency's tests run once. Missing modules produce `E_MODULE`, cycles `E_IMPORT_CYCLE`, and duplicate declarations `E_DUP`. Access through an unimported module produces `E_SCOPE`; an unknown function in an imported module produces `E_UNKNOWN`.
- The [loader](../src/lamal/modules.py) collects signatures before the [checker](../src/lamal/check.py) checks bodies, including conditions and arguments. Arity is checked before argument types. Direct and mutual calls are allowed, including in contracts.
- The [IR](../src/lamal/ir/lower.py) contains qualified call targets. The [verifier](../src/lamal/ir/verify.py) checks them against the type table before C generation. `--emit ir` prints functions from the entire graph.
- Arguments are evaluated left to right before the limit of 1024 active calls is checked, including the entry point. Attempting to create frame 1025 produces `E_CALL_DEPTH` at the callee name. Preconditions and postconditions share the same limit.
- The [C11 backend](../src/lamal/backend/c11.py) stores continuation addresses and SSA values in heap-allocated frames sized by the largest SSA ID in the graph. The [reference interpreter](../src/lamal/reference.py) uses an explicit Python stack for suspended computations. Both restore locals and evaluate `out` after return. Nested failures retain their original module, location, and `fn` field.

## Generating one expression

The following function has one hole in the comparison that selects the larger value.

```lamal
fn int choose int x y
return if ? x y
out and >= result x >= result y
test 7 3 7
test -5 0 0
test 2 2 2
```

```sh
src=examples/editor/choose.la
./bin/lamal interface "$src"
./bin/lamal holes "$src" --compact
./bin/lamal holes "$src" --context
mkdir -p build
printf '> x y\n' | ./bin/lamal fill "$src" --hole 0 > build/choose.la
./bin/lamal check build/choose.la
./bin/lamal test build/choose.la
```

The expected condition type is `bool`. The replacement `> x y` passes all three tests. `< x y` also has type `bool` but produces `E_OUT` on the first test. Run tests after substitution.

`interface` exports one module's public signatures, preconditions, and postconditions without bodies or tests. `holes` prints one JSON object per hole. `--compact` reduces the response for clients that already have the source. Alternatively, `--context` includes the current function signature, section, local expression, and visible call table. Table values have the form `[parameter_types,result_type]`. Neighboring function bodies and tests are excluded.

Only the root module may be incomplete, and only `interface`, `holes`, and `fill` allow holes during type checking. `fmt` handles one file syntactically. `check`, `build`, `test`, and `run` reject unfilled holes with `E_HOLE`.

## Batch repair

[batch.la](../examples/editor/batch.la) contains three holes. The first two are linked by equality. Their `exp` is `null` until at least one type is known. `related` lists linked IDs. Zero-based numbering is shared across functions in a file.

```sh
src=examples/editor/batch.la
./bin/lamal holes "$src"
mkdir -p build
printf '%s\n' '{"0":"x","1":"y","2":"- a b"}' | ./bin/lamal fill "$src" --batch > build/batch.la
./bin/lamal test build/batch.la
```

The [editor](../src/lamal/editor.py) accepts a nonempty JSON object without duplicate keys. IDs refer to the **original snapshot**. Partial replacement is allowed. Remaining holes are renumbered afterward. Any invalid item rejects the entire batch.

Each replacement must be one expression without comments or new holes. Section changes, attempts to add a test or declaration, and unknown IDs produce `E_PATCH`. A type mismatch produces `E_TYPE`. The program is reparsed and checked against the same dependency snapshot. The AST outside selected nodes must remain unchanged. All bytes outside the holes, including CRLF and comments, are preserved.

`fill` writes only to stdout. Redirecting it to the input file would truncate that file before the compiler starts. Save the result separately, alongside its dependencies when it has imports. Check that the snapshot is still current before writing from another tool.

## Cache and verification

`Session.analyze(path)` caches parsed modules, signatures, and type-checking results in process memory. A client is reused while its bytes and the public signatures of its direct dependencies, including contracts, remain unchanged. If a dependency body changes, the native build uses the new body. The cache persists across calls to one `Session`, including substitutions. Separate CLI commands do not share it.

`./tools/ci.sh` checks the 0.1–0.2 corpus, reference and native execution, depth limits at both optimization levels, names and loading order, caching, protection against overwriting dependencies, substitutions, and the [prefix experiment](../bench/README.md).

Version 0.2 compiles only `int` and `bool`. Strings, collections, ranges, and records are planned for 0.3. The `verify` command is not yet implemented.
