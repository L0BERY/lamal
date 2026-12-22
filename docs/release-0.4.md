# lamal 0.4.0

For the current development build, see [composite proofs](protocol.md#5-formal-verification) and [collection benchmarks](../bench/README.md#collections). The example below now uses recursion for `unknown` because the development build supports strings.

This release adds contract verification for scalar functions and checked IR optimizations. The command is `./bin/lamal`. Source files use `.la`. Rename the root file and all imported files together when migrating from `.p`. The spelling of `use limits` stays the same. Builds protect existing source files with either extension.

## Prove a contract

The native compiler needs Python 3.12+ and GCC on Linux. Only contract verification needs the optional Z3 Python package. From the project root, install it in a virtual environment.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r tools/verify-requirements.txt
./bin/lamal verify examples/core/clamp.la
./bin/lamal verify examples/library/main.la
```

If the system Python has pip but lacks `ensurepip`, use these installation commands instead.

```sh
python3 -m venv --without-pip .venv
python3 -m pip --python .venv install -r tools/verify-requirements.txt
```

The launcher also recognizes the matching Python version in the checkout's `.venv` when using the system interpreter. If the solver is unavailable, `verify` reports `unknown` with an installation hint. The other commands work without Z3.

The [clamp example](../examples/core/clamp.la) checks a strong postcondition over every signed 32-bit input satisfying `lo <= hi`. Its status is shown below.

```json
{"v":1,"fn":"clamp.clamp","status":"proved"}
```

The [ratio example](../examples/core/ratio.la) now excludes both a zero divisor and the pair `[-2147483648, -1]`. The original precondition admitted this pair, whose quotient exceeds the signed 32-bit maximum. Passing it to the example now raises `E_IN`. The `div` operation still raises `E_OVERFLOW` when evaluated directly on those arguments.

[statuses.la](../examples/verification/statuses.la) demonstrates the four possible statuses. The first command below exits with code 4. The second reproduces one failing input and exits with code 3.

```sh
./bin/lamal verify examples/verification/statuses.la --timeout-ms 3000
printf '[5,0,9]\n' | ./bin/lamal run examples/verification/statuses.la --entry incorrect
```

| Function | Status | Explanation |
|---|---|---|
| `safe` | `proved` | The precondition excludes both zero division and the overflowing quotient |
| `incorrect` | `counterexample` | Returning the lower bound violates the exact result contract |
| `empty` | `vacuous` | No input satisfies the precondition |
| `countdown` | `unknown` | Recursion is outside the proof profile |

The [verifier](../src/lamal/verify.py) works on the typed source tree before optimization. It uses mathematical integers with a bounds check at each checked operation. Signed division uses the magnitude of the quotient and restores its sign. The remainder uses the mathematical quotient. The precondition itself must be defined on every typed input. Its truth then restricts the body. A callee's precondition is a caller obligation.

Lazy branches guard each possible violation. The solver searches the union of violations. For a satisfying input, the verifier selects the first active violation in evaluation order and checks its code, source span and owner by executing the original function in the [reference interpreter](../src/lamal/reference.py). A replay mismatch prevents a proof. Counterexample arguments may differ between solver versions. A weak postcondition can still admit the wrong algorithm.

Every root and dependency function gets a separate status in dependency order. The default limits per function are 3,000 ms and 20,000 translated expression visits, including inlined calls. Recursion, unsupported types, solver limits and incomplete analysis yield `unknown`. See the [protocol](protocol.md#5-formal-verification) for output streams and exit codes.

## Inspect optimized code

```sh
mkdir -p build
./bin/lamal build examples/v1/order.la --emit ir -O0 -o build/order.raw.ir
./bin/lamal build examples/v1/order.la --emit ir -O2 -o build/order.opt.ir
./bin/lamal build examples/v1/order.la -O2 --report -o build/order
```

The default `-O0` keeps the lowered graph. At `-O2` the [optimizer](../src/lamal/ir/optimize.py) applies four passes, checking the graph after each one.

1. Propagate constants through reachable block edges and remove branches with a known condition. Only fold operations with a valid result. Leave division by zero and checked overflows at their original locations.
2. Reuse an identical expression within a block after its first successful evaluation. Never reorder operands or reassociate arithmetic.
3. Remove unused values and join arguments. Retain checks and potentially failing operations, including unused eager initializers and calls.
4. Renumber live values to reduce the number of frame slots.

The [C11 backend](../src/lamal/backend/c11.py) can use direct calls for small scalar leaves at `-O2`. This lets GCC keep scalar accumulators in registers. Larger functions, recursive calls and owning values retain managed frames. The logical depth limit and runtime contracts apply on both paths. Verification never authorizes removal of a runtime contract.

See [native measurements](../bench/README.md#native-execution) and the [library design](libraries.md). Local libraries use ordinary source modules today.
