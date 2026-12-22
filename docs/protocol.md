# Compiler, runtime, and model interface

This is the draft of protocol version 1 for the [lamal 1.0 specification](language.md). [Release 0.4](release-0.4.md) supports the commands listed below. Composite values are supported in signatures, JSON input and output, contracts, and tests.

## 1. Commands

`lamal` is the executable name used throughout this document. Run `./bin/lamal` from the project root without a global installation. Source paths must end in `.la`. A different extension produces `E_USAGE`. All commands use the same source analysis and the language version associated with the release. Builds leave source files unchanged.

| Command | Action | stdout on success |
|---|---|---|
| `lamal check FILE` | Check the dependency graph, function bodies, and test constants without invoking a C compiler | Empty |
| `lamal fmt FILE` | Print canonical source, including any holes | Source |
| `lamal fmt FILE --check` | Compare the file with its formatted form | Empty |
| `lamal interface FILE` | Export signatures, type schemas, and contracts without implementations | JSON |
| `lamal holes FILE` | Collect constraints for each `?` | One JSON object per line |
| `lamal holes FILE --context` | Include the current section, contract, and available calls | One JSON object per hole |
| `lamal fill FILE --hole N` | Read one expression from stdin, validate the substitution, and print the updated source | Source |
| `lamal fill FILE --batch` | Read a JSON object mapping hole IDs to expressions and validate all replacements against the same snapshot | Source |
| `lamal build FILE --entry NAME -o PATH` | Create a native executable | Empty |
| `lamal run FILE --entry NAME` | Build a temporary executable and forward the standard streams | One JSON result |
| `lamal test FILE` | Build and run the built-in tests of all modules | An object with `passed` and `failed` counts |
| `lamal verify FILE [--timeout-ms N]` | Check supported proof obligations | Status objects per function |

Without `--entry`, `build` and `run` select `main` in the root module. A missing entry point produces `E_ENTRY`. Other commands do not require `main`. With `build`, `--emit c` and `--emit ir` write the selected representation to `PATH` instead of an executable. `-O0` and `-O2` must have identical observable behavior. The default is `-O0`. The build writes its output atomically after all checks succeed. The output path must not refer to any source file, including through a link. The compiler protects existing `.la` files outside the loaded project as well.

With `build --report`, a successful build writes one JSON object to stdout. Fields include `v`, `compiler`, `version`, `entry`, `artifact`, `optimization`, `passes`, `target`, `gcc`, `flags`, `python`, `before` and `after`. The two counts objects describe blocks and instructions across all modules. For IR or C output the compiler does not invoke GCC, so `target` and `gcc` are null and `flags` is empty.

Exit codes are fixed. `0` means success, `1` a source or substitution error or a formatting mismatch, `2` a test mismatch, `3` an input or runtime error, `4` an unproved obligation, `64` invalid command arguments, and `70` a tool or environment failure. Reporting valid holes with `holes` or leaving holes after `fill` counts as success. Errors are reported on stderr. The test runner stops at the first mismatch and prints its count object even when it exits with code 2.

## 2. Pure program input and output

The native program reads exactly one UTF-8 JSON array from stdin and writes one JSON value followed by LF to stdout. Array positions correspond to entry-point parameters. A function without parameters takes `[]`. Trailing whitespace is allowed. Extra values, duplicate keys, shape or type mismatches, invalid strings, and out-of-range numbers produce `E_INPUT` before execution. Validation proceeds left to right in signature order and in declaration order for record fields. Command-line arguments are not passed to the pure program.

| Type | JSON representation |
|---|---|
| `int`, `i64`, `u8`, `u32`, `u64`, `range` | An integer literal within the declared bounds, without a fraction or exponent |
| `f32`, `f64` | A JSON number, rounded directly to the declared binary format. The rounded value must be finite |
| `bytes` | A JSON array of integer octets from 0 to 255. The source literal `bytes "00ff"` corresponds to `[0,255]` |
| `bool`, `str` | A Boolean or a string within the language's character set |
| `array`, `vec` | An array of elements. For `array`, the length must match exactly |
| `pair A B` | A two-element array |
| `[tuple A B …]` | An array of the declared length with each position checked against its own type |
| Enum | The member name as a case-sensitive string, for example `"ready"` |
| `dict K V` | An array of two-element arrays in insertion order, for example `[["a",1],["b",2]]` |
| `set T` | An array of distinct values in insertion order, for example `[2,1]` |
| Record | An object with exactly the declared fields. Input field order is unrestricted, and output follows declaration order |
| `opt T` | `{"none":true}` or `{"some":value}` |
| `res T E` | `{"ok":value}` or `{"err":value}` |

The dictionary format supports keys of every type, including tuples. Both empty dictionaries and empty sets use `[]`. Each complete entry is validated before checking its key for uniqueness under [language equality](language.md#dictionaries-and-sets). A duplicate key or set element produces `E_INPUT` at the repeated entry, even when two distinct numbers round to the same floating-point key. For a single `dict str int` parameter, `[[["a",1],["a",2]]]` fails at `/0/1`. In `[[["a",true]]]` the invalid value is at `/0/0/1`. JSON output and counterexamples retain insertion order.

The new integer types in 0.5.0-dev use unquoted decimal JSON numbers. For example, an argument of type `u64` accepts `[18446744073709551615]`. Clients that store all JSON numbers as binary64 can lose precision above 2⁵³ − 1. Use an integer-preserving JSON parser for input, output and counterexamples.

Floating-point output uses decimal numbers with enough digits for a binary64 reader to recover the exact stored value. For example, `f32 0.1` prints `0.10000000149011612` and `f64 0.1` prints `0.1`. Both signs of zero print `0.0`. Quoted numbers, hexadecimal numbers, NaN and infinities produce `E_INPUT`. A `bytes` input of `[0,256]` in the first argument reports path `/0/1`.

Output is compact, with no whitespace outside strings, literal Unicode characters, and the five escape sequences supported by the source language. There is no `null` value. An `err` value of type `res` is a normal result and exits with code 0. On a runtime failure, stdout is empty. Failed reads and writes report `E_IO` and exit with code 70. A write failure can leave partial output, which the caller must discard.

```sh
lamal build examples/v1/order.la -o ./order
printf '%s\n' '[[{"price":9,"count":3},{"price":5,"count":1}],50]' | ./order
```

The expected output is `18`. The program computes costs of `27` and `5` and subtracts their sum from the budget of `50`. An external wrapper can retain input history and repeat the computation. Source code has no access to that history.

## 3. Diagnostics

The [JSON Schema](../spec/diagnostic.schema.json) defines the fields and valid code–phase combinations. Each diagnostic occupies one line, without color codes or host tracebacks. Key order is insignificant. Required fields include the version `v`, `phase`, `code`, the file path `file` relative to the build root, `line`, `col`, and the half-open byte range `[start,end)` in the original UTF-8 source before CRLF normalization. Byte offsets start at zero. Lines and columns start at one. Columns count Unicode scalar values, with each tab counting as one. At EOF the range is empty. For an encoding error, the column follows the last valid character. An unlocated diagnostic has an empty `file` and four zero location numbers.

For `bad.la` containing `fn int f int x`, LF, `return + x true`, and LF, the range points to `true`.

```json
{"v":1,"phase":"check","code":"E_TYPE","file":"bad.la","line":2,"col":12,"start":26,"end":30,"exp":"int","got":"bool"}
```

| Phase | Codes and meaning |
|---|---|
| `lex` | `E_UTF8` for encoding or BOM errors, `E_LEX` for invalid characters, formats, or token boundaries |
| `parse` | `E_SYNTAX` for an unexpected token or EOF, `E_DEPTH` for the tree depth limit |
| `check` | `E_MODULE`, `E_IMPORT_CYCLE`, `E_DUP`, `E_UNKNOWN`, `E_SCOPE`, `E_REPEAT_TYPE`, `E_TYPE_CYCLE`, `E_FIELD` for declaration and name resolution errors |
| `check` | `E_TYPE`, `E_ARITY`, `E_RANGE`, `E_LENGTH`, `E_LITERAL`, `E_FAIL_CODE`, `E_ENTRY` for type, argument count, bounds, length, test literal, expected error code, or entry-point errors |
| `check` | `E_UNSUPPORTED` for a construct from a later language version. `reason` gives the current subset version |
| `edit` | `E_HOLE` for a hole, `E_PATCH` for an invalid replacement or unknown hole ID |
| `build` | `E_BACKEND` for code generation, C compilation, or linking errors |
| `input` | `E_INPUT`. When present, `path` identifies the invalid argument, for example `/0/1/count` |
| `run` | `E_IN`, `E_ASSERT`, `E_OUT`, `E_OVERFLOW`, `E_DIV_ZERO`, `E_SIZE`, `E_COUNT`, `E_CALL_DEPTH`. Only these codes are permitted in `fails` |
| `test` | `E_TEST` for a mismatch. `exp` and `got` contain `{"value":…}` or `{"error":…}` |
| `verify` | `E_COUNTEREXAMPLE`, `E_UNPROVED`, `E_VACUOUS` for a counterexample, missing proof, or empty valid input domain |
| `tool` | `E_USAGE`, `E_IO`, `E_RESOURCE`, `E_INTERNAL` for invocation, filesystem, resource, or internal errors |

`E_TYPE` includes the expected and actual types in canonical form. In incomplete source, `?` can mark an unknown component of a type such as `opt ?`. `E_ARITY` includes two counts. A failure while evaluating a condition points to the failing operation. A false condition points to `in`, `assert`, or `out` itself. A test mismatch points to `test`. A nested call retains the original failure location and, when available, the qualified function name in `fn`.

For reproducibility, modules are traversed depth first in `use` order. Each file is fully lexed and parsed when loaded. An edge back to an active vertex ends traversal with an error. Dependencies precede their importers, and each module is processed once. Declarations and types are checked first, followed by bodies and test data in source order, then the entry point. Within an expression, names and arity are checked before arguments, which are checked left to right. Only the first error is reported by default. In structurally valid source with holes, an independent static error takes precedence over the first `E_HOLE`. Tests run in the same module and declaration order.

### Compact diagnostics for models

For `check`, `holes`, and `fill`, `--compact` selects the compact projection of protocol 1. Each line is an array of the form `[code,file,start,end,exp,got]`. Missing values are represented by `null`. For `E_HOLE`, the last element is `[hole,scope,related]`; an independent hole has an empty `related` array. Successful `fill` output remains source text.

```json
["E_TYPE","bad.la",26,30,"int","bool"]
```

```json
["E_HOLE","choose.la",32,33,"bool",[0,{"x":"int","y":"int"},[]]]
```

The client needs the same UTF-8 snapshot to recover line and column. The code determines the phase. Other optional details are omitted. For the type error above, the full form used 43 `o200k_base` tokens without a final LF and the compact form used 15. Qwen2.5-Coder used 46 and 17 respectively. This is a local measurement for one diagnostic.

## 4. Code generation interface

`interface` returns an object with `v`, `module`, `uses`, `records` and `functions`. A module declaring enums also includes `enums`, an array of objects such as `{"name":"State","members":["ready","busy","done"]}`. All lists preserve declaration order. `uses` lists module names. Records contain `name` and `fields`. Functions contain `name`, `args`, `ret`, `in` and `out`. Fields and parameters are pairs of strings containing the name and type. An absent contract is `null` in the metadata. Contracts are serialized as canonical expressions. These metadata values are separate from program values.

```json
{"v":1,"module":"limits","uses":[],"records":[],"functions":[{"name":"clamp","args":[["x","int"],["lo","int"],["hi","int"]],"ret":"int","in":"<= lo hi","out":"== result if < x lo lo if > x hi hi x"}]}
```

`holes` checks the dependency graph. Dependencies must be complete. It emits an `E_HOLE` object for each hole in the root file, ordered by byte offset. In this mode these objects are stdout data. Hole IDs start at zero and apply to the current text version. `scope` contains only visible values. Request signatures separately with `interface`.

For the following `choose.la`, the hole expects a Boolean condition.

```lamal
fn int choose int x y
return if ? x y
```

```json
{"v":1,"phase":"edit","code":"E_HOLE","file":"choose.la","line":2,"col":11,"start":32,"end":33,"hole":0,"exp":"bool","scope":{"x":"int","y":"int"}}
```

If there is no unique expected type yet, `exp` is `null`. `related` lists other holes required to have the same type. The holes in `== ? ?` and those in `== some ? some ?` are related. In `== some ? none int` the expected type is `int`. The editor does not assume `int` or reject a valid continuation on the basis of incomplete information.

`fill` accepts exactly one expression without comments or new holes. It replaces only the selected `?` range in the original snapshot. Reparsing must preserve the tree outside that node. A shape mismatch produces `E_PATCH`; an incorrect expression type produces `E_TYPE`. Other holes may remain and are renumbered after replacement. The client must check that the snapshot is still current before applying the result. A successful substitution does not establish algorithmic correctness.

For generation, freeze the signature, contracts, and external tests. Give the model the interface and the source near the hole. After substitution, run `check`, `test`, and hidden checks. If the decoder is accessible, constrain valid continuations by checking each candidate byte sequence against a temporary lexer and parser state. A candidate may contain part of an identifier, several tokens, or part of a UTF-8 character. Generation may end only after a complete expression. Defer a type constraint when its type is unknown.

## 5. Formal verification

The 0.5.0 development profile covers nonrecursive functions over scalar and composite values. The [0.4.0 release](release-0.4.md) supported only `int` and `bool`. For each function, verification checks that the precondition is defined for all typed inputs, that at least one valid input exists, that execution cannot fail, that callee preconditions hold, and that the postcondition holds for valid inputs. Without `out`, only execution safety and explicit assertions are checked.

| Status | Meaning |
|---|---|
| `proved` | All obligations are proved and a valid input exists |
| `counterexample` | An input was found and reproduced by the reference implementation. The diagnostic includes `args` |
| `vacuous` | The `in` condition is false for every permitted parameter value |
| `unknown` | Insufficient information, an unsupported operation, or an exhausted solver limit. `reason` explains why |

Statuses are returned on stdout with `v` and `fn`. Associated errors go to stderr. Exit code 0 requires every function to be `proved`. Runtime checks remain in the executable regardless of status. Contract quality requires separate review. For example, `out >= result lo` permits a function that always returns `lo`.

The compiler emits one JSON object per line in dependency and declaration order, including imported functions. `fn` is the qualified name of the function under verification. `status` is one of the four values above. A counterexample includes `args` and the runtime error code in `reason`. The accompanying `E_COUNTEREXAMPLE` diagnostic identifies the original failure location and gives the failing function and code in `got`. An unsupported function or exhausted limit emits `E_UNPROVED`. An empty domain emits `E_VACUOUS`. Any of these results sets exit code 4. Static errors including holes stop verification and use normal source diagnostics.

### Floating-point contracts

The verifier uses the Z3 floating-point sorts with exponent and significand widths (8, 24) and (11, 53). It constrains inputs to finite values with canonical zero, including inside arrays and records. Decimal constants enter the solver through their rounded IEEE bits. Each addition, subtraction, multiplication and division uses round-to-nearest with ties to even. The verifier checks division by zero, overflow after rounding, narrowing and truncating casts on their active execution paths. Every step of `sum` rounds separately.

The meaning of `proved` includes the [rounding rules](language.md#floating-point-precision) of the declared format. A proof about `f32` does not establish a property over mathematical real numbers. Equality is exact. The verifier decodes floating-point counterexamples from their bits and replays them in the reference interpreter. A mismatch, incomplete model or exhausted time budget returns `unknown`. Binary64 division and conversions can be expensive to solve.

```sh
./bin/lamal verify examples/v1/precision.la
```

All five functions in this example should be `proved`. Changing the postcondition of `decimal` to `out == result 0.3` gives a counterexample with `args=[]` and `reason=E_OUT`.

### Composite values and proof limits

Run the following command after installing Z3 as described in the [installation notes](release-0.4.md#prove-a-contract).

```sh
./bin/lamal verify examples/verification/composite.la
```

All four functions in [the example](../examples/verification/composite.la) should be `proved`. A `Quote` bounds its price and units to 0 through 100. The `total` precondition permits up to four items, so each product and every partial sum fit in `int`. The `pick` example proves the index is safe for vectors of any valid length.

| Values | Symbolic behavior |
|---|---|
| `range`, `pair`, tuples, records | Preserve bounds, component order, projections and nested types. Tuple indices are checked statically |
| Enums | Limit each value to the member ordinals of its own declaration. Decode witnesses back to member names |
| `dict`, `set` | Constrain unique keys, check growth and model insertion order. Compare contents independently of order |
| `opt`, `res` | Check only the active payload. Guard each `match` arm by its constructor |
| `str` | Model the permitted Unicode scalar values. Indexing yields an optional one-scalar string |
| `bytes` | Model a sequence of values in 0 through 255. Packing and unpacking preserve the logical length and each octet |
| `vec`, `array` | Model a logical length and typed elements. Equality ignores unused storage |

The [SMT translation](../src/lamal/symbolic.py) restricts inputs to their declared types. It uses symbolic indexing for `at`, `concat`, `push` and `zip`, including the signed length limit. A `map` callback is checked at an arbitrary valid index, and its result is defined at every index. These operations have no fixed 32-element input limit.

#### Dictionary and set contracts

For length `n` the verifier constrains the positions `0 ≤ i < n`. Every key and value must be valid and keys at different positions must compare unequal. For example, `in > len s 2` on a `set bool` is `vacuous`. Two collections compare equal exactly when their sizes match and every entry of one has an equal entry in the other. A contract requiring a specific traversal order must compare `to_vec` results.

Lookup uses the unique matching index, or `n` if every entry misses. This rule also determines `has`, replacement and removal. Removal shifts the following entries left. An insertion at `n` requires `n < 2147483647` to exclude `E_SIZE`. Replacing an existing entry requires no spare capacity. For example, `in has d k` is enough to prove that `put d k v` preserves length.

Small literal searches can expand directly. For symbolic lengths the verifier uses quantified constraints, with independent lookup positions for each active `map` index. There is no assumed bound of 32 entries. Quantifiers over nested keys and large collections can lead to `unknown`. An incomplete solver result or a counterexample that cannot be replayed never counts as a proof. Run `./bin/lamal verify examples/v1/catalog.la` to check [four examples](../examples/v1/catalog.la).

#### Iteration and resource limits

`sum`, `sort`, `repeat`, `filter`, `find` and `fold` use finite expansion. The verifier checks that the current path implies at most 32 iterations per operation. It checks every partial sum, each callback precondition, and the early exit of `find`. When coverage cannot be established, the solver can still search for a counterexample on executions of up to four iterations. A successful search requires replay. Incomplete coverage always prevents `proved`. `unknown` can often be resolved by adding a meaningful length precondition or using a fixed-size array.

The default budget per function is 3,000 ms and 20,000 symbolic visits, including inlined calls, composite values and repeated subexpressions expanded when binding a symbolic index. `--timeout-ms` accepts integers from 1 through 2147483647. The deadline covers symbolic analysis, solver checks and counterexample replay. Checks are cooperative, so individual solver calls may finish after the deadline.

Replay limits decoded inputs to 4,096 value nodes and charges up to one million collection elements across all executed callbacks. An input is excluded from replay if any valid index of a `map` would require a truncated callback. Missing Z3, recursion, exhausted limits, an inconclusive solver response or a replay mismatch produce `unknown`. Runtime checks remain active.
