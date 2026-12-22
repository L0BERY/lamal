# .p compiler 0.3.0

This release completes steps 8 and 9 of the [compiler plan](compiler.md). Builds use Python 3.12+ and GCC on Linux or WSL. The generator emits a standalone C11 translation unit. The executable reads one JSON array from stdin and requires only the system C library.

## An order across two modules

[prices.p](../examples/v1/prices.p) declares the `Item` record and the `cost` function. [order.p](../examples/v1/order.p) imports them and computes the remaining budget. This function sums the cost of all items.

```p
use prices

fn int total vec prices.Item items
let vec int costs map prices.cost items
assert == len items len costs
return sum costs
out >= result 0
test [vec prices.Item (prices.Item 9 3) (prices.Item 5 1)] 32
```

Build the application from the project root.

```sh
mkdir -p build
./bin/p interface examples/v1/prices.p
./bin/p test examples/v1/order.p -O2
./bin/p build examples/v1/order.p --emit ir -o build/order.ir
./bin/p build examples/v1/order.p --emit c -o build/order.c
./bin/p build examples/v1/order.p -O2 -o build/order
printf '%s\n' '[[{"price":9,"count":3},{"price":5,"count":1}],50]' | ./build/order
```

The built-in tests of both modules return `{"passed":8,"failed":0}`. The last invocation prints `18`. An incorrectly typed field produces `E_INPUT` before `main` is called. A negative price has a valid type but violates the precondition of `prices.cost`, producing `E_IN` at a location in `prices.p`.

## Values and operations

| Feature | Rule |
|---|---|
| `range L H` | `bound` checks a constant, `fit` returns an optional checked conversion, and `wide` explicitly converts to `int`. Bounds are inclusive. |
| `pair A B` and records | Pairs have `first` and `second`. Records have positional constructors and named field access. Record identity includes the module and type name. Cyclic definitions are forbidden. |
| `opt T` and `res T E` | `match` checks the tag and evaluates only one branch. An `err` value returns normally with exit code 0. |
| `str` | Length and indexing use Unicode scalar values. No normalization is performed. A composed character may occupy several positions. |
| `vec T` and `array N T` | `at` returns `opt T`. `to_vec` removes the length constraint and `fix N` checks the length. `zip` stops at the shorter sequence. |
| Traversal | `map` preserves container shape, and `filter` returns a vector. `find` stops at the first match. `fold` and `sum` traverse left to right. `repeat` evaluates both arguments before checking the count. |
| Comparison and copying | `==` and `!=` compare same-type values structurally. `sort` sorts a copy. `push` and `concat` leave operands unchanged. |

See the [specification](language.md) for complete rules and signatures. Run the [variant](../examples/v1/types.p) and [collection](../examples/v1/collections.p) examples independently.

```sh
printf '[3,0]\n' | ./bin/p run examples/v1/types.p --entry divide
printf '["я🙂"]\n' | ./bin/p run examples/v1/collections.p --entry size
printf '[[2,4,8],-1,99]\n' | ./bin/p run examples/v1/collections.p --entry pick
```

The results are `{"err":"zero"}`, `2`, and `99` respectively. Dividing `-2147483648` by `-1` in `divide` produces `E_OVERFLOW`, empty stdout, and exit code 3.

## Runtime and ownership

[Declaration checking](../src/p/declarations.py) resolves record dependencies before checking bodies. `interface` emits `records` with fields in declaration order. Changing an imported record schema updates dependent signatures and invalidates client checking results. The [IR verifier](../src/p/ir/verify.py) checks operation types, signature agreement, and access to variant payloads only along edges with the matching tag.

The [generator](../src/p/backend/instructions.py) emits a loop for each traversal, calling the known function directly. The counter and accumulator live in the caller's frame. Recursion and calls within traversals share the limit of 1024 active calls.

The [runtime](../runtime/values.h) stores composite values in immutable, reference-counted blocks with a type descriptor ID. Strings track byte and scalar counts separately.

- Input arguments, block parameters, projection results, and container elements own references. Copying an existing value into a new slot increments its reference count.
- Return retains the reference until frame cleanup. The caller adopts it into its slot. Replacing an accumulator releases its previous value.
- An intermediate `map` or `filter` buffer belongs to the current frame until the operation completes. Programs cannot mutate it or access partial results.
- Failure releases all active frames. The [JSON wrapper](../runtime/json.h) also releases partially read arguments and test results. On invalid input, `path` may identify an argument, such as `/0`.

## Release checks

```sh
./tools/ci.sh
```

With the dependencies from [tools/requirements.txt](../tools/requirements.txt) installed, run `python3 tools/check_spec.py --compiler ./bin/p --release 0.3`. The corpus contains 61 cases. Execution cases are checked at both `-O0` and `-O2`. [Additional tests](../tests/test_values.py) compare native programs with the [reference interpreter](../src/p/reference.py) and exercise malformed JSON, editor behavior, and the type cache.

`python3 tools/check_memory.py` requires GCC with AddressSanitizer, LeakSanitizer, and UndefinedBehaviorSanitizer. The [memory checks](../tools/check_memory.py) cover all eight runtime error codes, input errors, stopping at the first test mismatch, and successive individual allocation failures. For `E_SIZE`, test C code supplies an object with length `INT32_MAX` without allocating a huge array. This checks that the operation fails before accessing elements.

Contracts run on every call. Formal `verify` support and IR-level optimizations are planned for 0.4.
