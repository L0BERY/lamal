<h1 align="center">lamal</h1>

<p align="center">
  <strong>A compiled language for code generation and repair by language models</strong>
</p>

<p align="center">
  <a href="https://github.com/L0BERY/lamal/actions/workflows/ci.yml"><img src="https://github.com/L0BERY/lamal/actions/workflows/ci.yml/badge.svg?branch=main" alt="lamal CI"></a>
  &nbsp; <code>0.5.0-dev</code> &nbsp; · &nbsp; Linux / WSL &nbsp; · &nbsp; <code>.la</code>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#contracts-in-action">Contracts</a> ·
  <a href="examples">Examples</a> ·
  <a href="docs/language.md">Language guide</a> ·
  <a href="docs/protocol.md">Compiler API</a> ·
  <a href="bench/README.md#collections">Benchmarks</a>
</p>

---

With **lamal**, you can give a model a function signature, a contract, and a few tests, then ask it to write **one missing expression**. The compiler tells the model which values it can use, checks its answer, and can produce an input that exposes a bug.

Take [`choose.la`](examples/editor/choose.la). The function should return the larger of two integers. What goes in place of `?`?

```lamal
fn int choose int x y
return if ? x y
out and >= result x >= result y
test 7 3 7
test -5 0 0
test 2 2 2
```

The `?` is a **typed hole**. Here it needs a Boolean expression. The `if` selects either `x` or `y`, and the `out` contract requires the result to be at least as large as both.

| Candidate | Meaning | Tests | Formal verification |
|---|---|---|---|
| `> x 0` | Choose `x` when it is positive | 3/3 pass | Fails for `x = 1`, `y = 2` |
| `> x y` | Choose `x` when it is larger | 3/3 pass | **Proved** for every pair of signed 32-bit integers |

Both candidates satisfy the type checker and all three examples. The contract catches the difference.

## Quick start

You need **Python 3.12+** and **GCC** on Linux or WSL. The compiler uses the Python standard library for normal builds. You can run this entire example locally without a model, API key, or solver.

```sh
git clone https://github.com/L0BERY/lamal.git
cd lamal
./bin/lamal --version
```

**1. Inspect the missing expression.** The compiler reports hole `0`, the expected type `bool`, and the two integers in scope.

```sh
./bin/lamal holes examples/editor/choose.la
```

**2. Supply a candidate.** `fill` checks the replacement and writes the completed source to stdout. The original template stays intact.

```sh
mkdir -p build
printf '> x y\n' | ./bin/lamal fill examples/editor/choose.la --hole 0 > build/choose.la
./bin/lamal test build/choose.la
```

```json
{"passed":3,"failed":0}
```

**3. Build and run a native executable.** Arguments arrive as a JSON array on stdin. The program writes one JSON result to stdout.

```sh
./bin/lamal build build/choose.la --entry choose -O2 -o build/choose
printf '[1,2]\n' | ./build/choose
```

The program prints `2`. The executable runs without Python or the compiler. If your entry point is named `main`, you can omit `--entry`.

## Contracts in action

Contracts run in native builds, including at `-O2`. The optional `verify` command uses Z3 to check all permitted inputs within the [supported proof profile](docs/protocol.md#5-formal-verification).

Install the solver once from the repository root, then verify the function you just built.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r tools/verify-requirements.txt
./bin/lamal verify build/choose.la
```

<details>
<summary>Installing Z3 when Python lacks <code>ensurepip</code></summary>

If your system has pip, use it to install the solver into a virtual environment.

```sh
python3 -m venv --without-pip .venv
python3 -m pip --python .venv install -r tools/verify-requirements.txt
./bin/lamal verify build/choose.la
```

</details>

The verifier reports one status per function.

```json
{"v":1,"fn":"choose.choose","status":"proved"}
```

<details>
<summary><strong>Try the candidate that passes every test but breaks the contract</strong></summary>

```sh
printf '> x 0\n' | ./bin/lamal fill examples/editor/choose.la --hole 0 > build/guess.la
./bin/lamal test build/guess.la
./bin/lamal verify build/guess.la
```

The tests pass. Verification exits with code `4` and reports a counterexample like this one.

```json
{"v":1,"fn":"guess.choose","status":"counterexample","args":[1,2],"reason":"E_OUT"}
```

For `[1,2]`, the condition `1 > 0` selects `1`, which violates `result >= y`. The verifier replays the input in the reference interpreter before reporting it. The solver may find a different failing pair.

</details>

A proof is only as strong as the contract. `vacuous` means no input satisfies the precondition. `unknown` means the verifier could not establish a result. Recursion and loops that require more than 32 steps of symbolic expansion can produce `unknown`. Operations such as indexing and `map` support arbitrary valid lengths.

## Reading lamal

Operators come **before** their operands. Read `+ x 1` as `x + 1` and `if condition a b` as “choose `a` when the condition is true, otherwise choose `b`.” Each built-in operator takes a fixed number of arguments. Calls to user-defined functions use parentheses.

The [shopping cart example](examples/verification/composite.la) shows how types and contracts work together.

```lamal
type Quote range 0 100 price units

fn int cost Quote q
return * wide field price q wide field units q
out and >= result 0 <= result 10000

fn int total vec Quote cart
in <= len cart 4
return sum map cost cart
out and >= result 0 <= result 40000
```

Each `Quote` has a price and a unit count between 0 and 100. `wide` converts a bounded value to an `int`. The expression `sum map cost cart` computes each line's cost and adds them up. The `in` contract limits the cart to four lines, so its total cannot exceed 40,000.

```sh
./bin/lamal verify examples/verification/composite.la
printf '[[{"price":9,"units":3},{"price":5,"units":1}]]\n' | ./bin/lamal run examples/verification/composite.la --entry total
```

The result is `32`. Try changing a price to `101` to see how the program reports an invalid field.

The [catalog example](examples/v1/catalog.la) uses an enum as a dictionary key, a set of states and a tuple containing values of three types. Try updating a count and checking all four contracts.

```sh
printf '[[["busy",2]],"busy",5]\n' | ./bin/lamal run examples/v1/catalog.la --entry update
./bin/lamal verify examples/v1/catalog.la
```

The update returns `[["busy",5]]`. A missing key would be appended. See the [collection rules](docs/language.md#dictionaries-and-sets) and [JSON formats](docs/protocol.md).

## Design and tooling

| Feature | What it gives you |
|---|---|
| Pure functions and immutable values | Reproduce a failure from the source and its JSON arguments. |
| [Checked integers](examples/v1/integers.la) | Use `int`, `i64`, `u8`, `u32` and `u64`. Arithmetic and conversions report overflow at the operation that caused it, even in optimized builds. |
| [Floating-point arithmetic](docs/language.md#floating-point-precision) | Use finite `f32` and `f64` values. Each operation rounds to its declared precision, including in [contract proofs](docs/protocol.md#floating-point-contracts). |
| [Binary data](examples/v1/precision.la) | Write `bytes "00ff"` for two octets. Pack and unpack `u8` collections and exchange binary values as JSON arrays. |
| Records, pairs, ranges, `opt` and `res` | Express valid inputs, missing values and recoverable errors in the type system. |
| [Enums and tuples](docs/language.md#enums-and-tuples) | Declare named alternatives with `enum` and select a tuple component with `nth`. |
| [Dictionaries and sets](examples/v1/catalog.la) | Use `lookup` for optional values and `has` for membership. Updates preserve the original collection. |
| Strings, arrays and vectors | Process Unicode text and collections with `map`, `filter`, `fold`, `find` and `sort`. |
| Local modules | Import a neighboring `limits.la` with `use limits` and call `(limits.clamp x 0 100)`. |
| Machine-readable tools | Use `interface`, `holes` and `fill` to integrate a model. JSON diagnostics include source locations. |

The compiler translates typed code into [SSA](docs/compiler.md), emits C11, and invokes GCC. At `-O2` it can pack integer vectors and combine adjacent collection operations into one loop while preserving error order. See the [Rust comparison](bench/README.md#collections) for separate measurements of computation and end-to-end execution.

## Explore the project

| Goal | Start here |
|---|---|
| Learn the language | [Specification](docs/language.md) · [Runnable examples](examples/v1) · [Grammar](spec/language.lark) |
| Connect a model or editor | [CLI and JSON protocol](docs/protocol.md) · [Templates](examples/editor) · [Diagnostic schema](spec/diagnostic.schema.json) |
| Organize a project | [Local library example](examples/library) · [Package system proposal](docs/libraries.md) |
| Understand the compiler | [Architecture and roadmap](docs/compiler.md) · [0.4 migration guide](docs/release-0.4.md) |
| Evaluate the design | [Tokenization experiment](experiment/README.md) · [Benchmarks](bench/README.md) · [Test corpus](spec/cases.json) |

**Development status** · lamal is experimental. Syntax and tooling may change before 1.0. Measuring how often models solve tasks correctly and how many tokens they use per solution is an [open research question](docs/compiler.md#step-12-evaluate-benefits-for-language-models).

<details>
<summary><strong>Run the compiler test suite</strong></summary>

```sh
./tools/ci.sh
```

The [CI script](tools/ci.sh) checks documentation, specification fixtures, compiler behavior, native execution and memory safety. It also [compares proof results with exhaustive execution](tools/check_proofs.py) on a small finite domain. Use GCC with AddressSanitizer and UndefinedBehaviorSanitizer support. The script installs missing test dependencies in a temporary directory using pip.

</details>
