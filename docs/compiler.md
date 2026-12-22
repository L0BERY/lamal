# Native compiler implementation plan

[Language specification](language.md) · [Protocol](protocol.md) · [Test corpus](../spec/cases.json)

**Project status** Steps 0–5 shipped in [0.1.0](release-0.1.md), steps 6–7 in [0.2.0](release-0.2.md), and steps 8–9 in [0.3.0](release-0.3.md). Steps 10–11 shipped in [0.4.0](release-0.4.md). The 0.5.0 development build extends [contract verification](protocol.md#5-formal-verification) and specializes [collection operations](../bench/README.md#collections). See the [package proposal](libraries.md) for future library work. Run `./tools/ci.sh` from the project root to verify completed work.

## 1. Architecture

The initial target is Linux x86-64 under WSL. The compiler uses Python 3.12+, generated C11 and a C runtime library, with GCC producing the executable. This build path has been tested. The resulting program runs without Python. A single interface isolates the external C compiler so LLVM or WebAssembly can be added without changing language semantics.

`experiment/` remains a reference implementation of a limited subset. It combines parsing, type checking, and C emission in `Compiler.expr`. Separate these stages in the main compiler to support local editing, deterministic error ordering, and multiple code generation paths.

```text
UTF-8 source and source map
└─ Lexer → parser → AST
   ├─ Formatting with comments → fmt
   └─ Module and signature collection → name resolution → type checking
      ├─ Interfaces and partial AST → interface, holes, fill
      └─ Complete typed AST
         ├─ Reference execution → comparison with native execution
         ├─ Execution path conditions → SMT solver
         └─ SSA blocks → IR verification
            └─ Optimization → IR re-verification
               └─ C11 generator + runtime → GCC → executable
```

The reference interpreter supports tests and counterexample replay. Normal builds lower the typed AST to IR and emit C11. The solver and token-counting tools are optional for `check`, `build`, and `test`.

### Component responsibilities

| Component | Responsibility |
|---|---|
| `src/lamal/source.py`, `diagnostics.py` | Immutable source snapshots, byte ranges, line and column conversion, serialization |
| `src/lamal/lexer.py`, `parser.py`, `syntax.py` | Tokens, source AST, node IDs and locations |
| `src/lamal/format.py` | Canonical formatting with comments and comment-free model input |
| `src/lamal/modules.py`, `declarations.py` | Dependency graph, symbol tables, references to declarations |
| `src/lamal/types.py`, `check.py`, `constraints.py` | Structural types, nominal records and enums, contracts, typed expressions, hole constraints |
| `src/lamal/reference.py`, `values.py` | Independent interpreter with explicit language bounds and structural equality |
| `src/lamal/ir/` | Control-flow graph construction, invariant checking, safe transformations |
| `src/lamal/backend/c11.py` | Deterministic C identifiers, function emission, linker invocation |
| `runtime/` | Values, call stack, checked arithmetic, allocation, JSON conversion |
| `src/lamal/editor.py`, `verify.py` | Partial AST editing and proof obligations |
| `src/lamal/driver.py`, `bin/lamal` | Commands, exit codes, temporary files, atomic output publication |
| `tests/`, `bench/` | Conformance tests, program generators, diagnostic checks, model experiments |

### Boundary invariants

- `Span(file_id, start, end)` refers to original bytes. CRLF normalization retains a reverse mapping. Synthetic checks inherit the triggering node's range.
- The AST retains source names and order, including unexecuted branches. Comments are stored separately. Parsing does not require a function table.
- After name resolution, every reference contains a declaration ID. After type checking, every complete expression has one `TypeId`. Unknown types and `?` are forbidden at the IR boundary.
- Each IR instruction has a type, source range, and failure flag. Each value has exactly one definition. A potentially failing computation has an explicit error exit that optimizations must preserve.
- Errors are represented as data inside the runtime. Only the outer wrapper prints JSON and terminates the process, allowing multiple tests and nested-call diagnostics.

### Numeric precision and byte storage in 0.5.0-dev

The [reference arithmetic](../src/lamal/floating.py) converts decimal literals to exact ratios, computes arithmetic with rational operands and rounds once to the target grid. It handles subnormals and halfway cases with integer division. The C backend requires IEEE binary32 and binary64 with native evaluation precision and the default round-to-nearest environment. Generated floating-point operations use a typed volatile intermediate to preserve rounding boundaries. Keep fast-math and flush-to-zero disabled. The optimizer leaves floating-point calculations in the IR.

The runtime stores each `f32` as an exactly widened `double` between operations. The JSON reader uses `strtof` for `f32` and `strtod` for `f64` after validating decimal syntax. Both native and reference paths normalize zero. See the [proof profile](protocol.md#floating-point-contracts) for the corresponding SMT rules.

Each `bytes` object owns a contiguous array of octets at both optimization levels. Its length is explicit, so binary zero is ordinary data. Packing and unpacking copy the elements into the destination representation. The JSON boundary uses an array of integers.

### Native collections in 0.5.0-dev

An enum uses a scalar ordinal internally and its descriptor supplies the JSON member names. A tuple uses a descriptor with one type per position. The IR verifier checks `project` indices against the static product type and validates enum constants against the defining declaration.

The runtime stores dictionaries as arrays of pairs and sets as arrays of elements. Both preserve insertion order and accept composite keys. A lookup scans entries using language equality. An update copies references into a fresh object or retains the original when no change is needed. Literal construction uses private storage until all duplicate keys are resolved. Each lookup and update takes at most a linear number of key comparisons. Construction, duplicate validation and content equality can take a quadratic number. Comparing nested keys adds the cost of their own comparisons.

The [proof rules](protocol.md#dictionary-and-set-contracts) preserve both order and content. Optimizers must preserve insertion order even when two collections compare equal. Replacing one with the other can change `to_vec` or JSON output.

At `-O2`, the C runtime stores `vec int` and `array N int` elements in contiguous `int32_t` buffers. Container ownership stays with the enclosing object. The JSON reader fills those buffers directly. The generic representation remains available at `-O0` for differential testing.

The [loop emitter](../src/lamal/backend/loops.py) counts uses across the entire SSA graph, including edge arguments and returns. Within one basic block it combines adjacent `map` and `filter` producers with a final `len`, `sum` or `fold`. Every intermediate must have exactly one use and every callback must be eligible for a direct scalar call. The transformation happens during C emission, so `--emit ir` still shows each operation.

Eager error order is part of the language. When a downstream stage fails, the loop remembers its first error and continues all earlier stages. A later input can expose a failure in an earlier stage, which then takes priority. The logical depth check applies before the first callback on nonempty input. A sum checks every prefix for signed overflow.

Sorting retains an immutable input and operates on a fresh copy. The packed implementation uses comparison sorting below 256 elements, counting sort for a span of at most 65,536 values that fits within the element count, and four stable byte passes otherwise. The final pass flips the sign bit for signed ordering.

## 2. Release sequence

| Release | Steps | Verifiable outcome |
|---|---|---|
| 0.1 | 0–5 | End-to-end native compilation of one function, contracts, negative tests |
| 0.2 | 6–7 | Calls, modules, context generation, replacement validation |
| 0.3 | 8–9 | All types, Unicode, collections, multi-file applications |
| 0.4 | 10–11 | Formal verification of a subset and safe optimizations |
| 1.0 | 12–13 | Validated release, documentation, stable protocol, measurements |

The numbers describe work dependencies. Collect reference tasks for models from step 0. Evaluate generation metrics independently of compiler conformance.

## 3. Step-by-step implementation

### Step 0. Record baseline behavior

1. Run the existing `unittest` suite and `tools/check_spec.py --core`. Record tool versions and CI results.
2. Label cases in `spec/cases.json` with the first release that should support them. Add a successful case, a boundary case, and an error case for each new operation.
3. Set aside independent generation, comprehension, and repair tasks. Record expected results before tuning keywords.

**Done when** a clean checkout reproduces the baseline checks. Differences between `E_ARITH` and the new codes are documented in the test migration table. The original prototype is unchanged.

### Step 1. Source text, locations, and diagnostics

1. Implement `SourceFile` with original bytes, line-start offsets, and a CRLF mapping. Decode UTF-8 strictly.
2. Define `Diagnostic` according to the [schema](../spec/diagnostic.schema.json). Separate error data, full and compact JSON serialization, and exit status. Compare `--compact` output with the protocol examples.
3. Implement a lexer for identifiers, full keywords, negative integers, strings, and comments. Check boundaries before converting literals. Reject very long integers by comparing digit counts and digits.
4. Test BOMs, invalid UTF-8, characters outside the BMP, tokens after tabs, negative zero, CRLF, and EOF locations.

**Done when** diagnostics identify the exact original bytes and pass schema validation. Invalid source never produces a Python traceback.

### Step 2. Parser, AST, and formatter

1. Implement recursive descent from the [reference grammar](../spec/language.lark). Define built-in operations by arity and argument roles. Read calls and collection literals through their closing delimiters.
2. Separate parsing of types, expressions, and constant positions. Represent `?` as a distinct node. Batch parsing stops at the first syntax error. Editor recovery resumes at the next `fn`, `type`, `enum` or body section.
3. Preserve comments in the formatter. Check AST equality after printing, ignoring locations, and check `fmt(fmt(s)) = fmt(s)`.
4. Use Lark as an independent syntax check. Test token adjacency, depth, and semantic constraints separately.

**Done when** the parser accepts all positive cases, rejects syntactically invalid corpus cases, and locates extra or missing tokens. Changes to indentation and permitted separators preserve structure.

### Step 3. Static analysis of the core

1. Introduce `SymbolId` and a scope table. Initially support one function, `int`, and `bool`. Expand parameter groups into positional signatures.
2. Check initializers before introducing names. Check both `if` branches regardless of the condition, including unreachable code.
3. Use separate environments for each contract kind. `out` sees parameters and `result`. Reserve a representation for holes and a mode for checking complete files.
4. Check test arity, constant validity, types, and permitted `fails` codes. Implement `lamal check` without GCC.

**Done when** `return + x true` is rejected at `true` with `exp=int` and `got=bool`. `if true 1 false` is rejected. Both [core examples](../examples/core) pass static checks.

### Step 4. Reference execution and typed IR

1. Walk the checked tree in Python without `eval`. Compute integers exactly and check each node's bounds. Truncate division toward zero using absolute values and sign restoration, without floating-point division.
2. Represent branches as basic blocks. Pass results through join-block parameters. Store the code and location of each failure.
3. Verify terminators, branch argument counts and types, dominance of definitions over uses, return types, and absence of holes.
4. Implement stable textual numbering for `--emit ir`. Record short-circuit cases and cases with two possible failures.

**Done when** the reference interpreter reproduces numeric bounds and failure ordering, and deliberately corrupted IR is rejected before C generation.

#### Example lowering to IR

```lamal
fn int guarded int x y
return if == y 0 0 div x y
test 9 0 0
test 9 2 4
```

The following is a sketch of the IR. `checked_div` checks for zero and overflow. The fallback branch performs no division.

```text
entry(x:int, y:int)
  zero = eq y 0
  branch zero fallback divide
fallback
  jump join(0)
divide
  q = checked_div x y on_error fail(source_div)
  jump join(q)
join(value:int)
  return value
```

`fail(source_div)` denotes an exit with the original error code and division location. [MLIR block arguments](https://mlir.llvm.org/docs/LangRef/) provide a useful reference. This representation requires no MLIR dependency.

### Step 5. C11 generator, driver, and first build

1. Generate C names from numeric IDs. Encode strings and paths as data. Declare temporaries in source evaluation order. Use blocks and jumps instead of a single nested expression. See [C11 sections 6.5 and 6.5.2.2](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) for expression evaluation rules.
2. Widen both `int` operands to `int64_t` before arithmetic. Check the divisor before the operation and the range before narrowing. The remainder of the minimum integer by `-1` must be zero.
3. Return either a normal value or a failure explicitly. Add the `int` and `bool` I/O wrapper described in the [protocol](protocol.md). Use a separate entry point for built-in tests.
4. Implement `build`, `run`, `test`, and `--emit c`. Invoke GCC with an argument array, write to a temporary directory, and preserve the previous output on failure. Test paths containing spaces and Cyrillic characters.
5. Compare the reference interpreter with GCC at `-O0` and `-O2`. Include the original 234 input sets for the shared subset. Test numeric limits, eager `let`, and short-circuit evaluation separately.

**Done when** these commands work and the final invocation prints `9` without requiring Python at runtime.

```sh
lamal check examples/core/clamp.la
lamal test examples/core/clamp.la
lamal build examples/core/clamp.la --entry clamp -o ./clamp
printf '%s\n' '[17,0,9]' | ./clamp
```

### Step 6. Modules, calls, and recursion

1. Load the `use` graph, detect cycles, define deterministic traversal order, and prohibit transitive name access. Collect signatures before checking bodies.
2. Lower calls to IR with eagerly evaluated arguments. Track source locations across modules and propagate original error codes.
3. Implement a managed call stack with continuation addresses, live values, and data for `out`. Avoid dependence on the C stack or Python recursion limit. Use one depth counter for calls, contracts, and collection callbacks.
4. Export interfaces. Test direct and mutual recursion, forward references, distinct module names, and identical function names in different modules.

**Done when** [factorial](../examples/v1/recursive.la) returns `120` for `5` and `E_OVERFLOW` for `13`. Depth 1024 succeeds and 1025 fails. Import cycles are rejected before body analysis.

### Step 7. Incomplete code and local repair

1. Assign each hole a type variable. Unify constraints from signatures, parent expressions, and neighboring expressions. Report unresolved constraints without inventing a concrete type.
2. Implement `holes` and `fill`. Parse the entire replacement before substitution and compare the tree outside the original node afterward. Test attempts to add a second `return` or change a `test`.
3. Provide the model with the minimal interface and scope for batch repair. Recheck every result with the normal compiler. Test replacements against the original snapshot.
4. Measure prefix filtering separately from model generation, including partial tokens and UTF-8 sequences.

**Done when** valid replacements pass, invalid patches leave the source unchanged, and linked holes retain their type constraints.

### Step 8. Composite types and collections

1. Implement strings, ranges, pairs, records, options, results, vectors, and fixed-size arrays. Validate type parameters and reject cyclic record definitions.
2. Add constructors, field access, exhaustive matching, checked conversions, and collection operations. Preserve left-to-right evaluation and short-circuit behavior.
3. Lower composite operations to typed IR with explicit ownership and failure paths. Compare native results with the reference interpreter.

**Done when** the specification corpus covers valid values, invalid types, bounds, Unicode scalar indexing, and collection callback failures.

### Step 9. Runtime ownership and JSON

1. Implement immutable reference-counted values with type descriptors. Track both byte and scalar counts for strings.
2. Define ownership transfers for arguments, block parameters, projections, and container elements. Release temporary buffers and active frames on failure.
3. Implement JSON validation and serialization for all supported types. Report the path to invalid input.
4. Test allocation failures, partial input cleanup, and nested failures with memory sanitizers.

**Done when** multi-module programs agree with the reference interpreter at both optimization levels and memory checks pass.

### Step 10. Formal contract verification

1. Define the supported subset and the `verify` [protocol](protocol.md). Translate typed ASTs into execution path conditions. Use mathematical integers with explicit bounds or [Z3 bit vectors](https://microsoft.github.io/z3guide/docs/theories/Bitvectors/) with explicit overflow predicates.
2. Check that `in` is defined for all typed inputs and that at least one valid input exists. Search each reachable branch for violations of assertions, callee preconditions, arithmetic bounds, or `out`. Model only evaluated branches and truncate division toward zero.
3. Inline acyclic calls with renamed locals. Account for error ordering and call depth. Return `unknown` when analysis limits are exceeded.
4. Replay counterexamples in the reference interpreter. A mismatch indicates a verifier defect and must prevent a `proved` result. Report unsupported types and recursion with an explicit reason.

**Done when** a correct `clamp` with a strong contract is `proved`, replacing its body with `return lo` yields a reproducible counterexample, `in false` is `vacuous`, and unsupported programs are `unknown`. A weak contract demonstrates the limits of proof.

### Step 11. Optimization and reproducibility

1. Start with safe constant folding, unreachable block removal, and elimination of unused computations proven unable to fail. Preserve possible failures in unused `let` initializers. Do not turn a runtime failure into a build error.
2. Eliminate local duplicates only when path equivalence and value availability are proved. Do not reassociate checked addition. `+ + 2147483647 1 -1` must overflow.
3. Run IR verification and differential tests after each pass. Number entities in source order. Record compiler version, flags, target, and external tool versions in the build report.
4. Compare error codes, modules, and locations across the reference interpreter, `-O0`, and `-O2`. Compare successful canonical stdout byte for byte.

**Done when** directory enumeration order, locale, and working directory do not change results. A branch with two possible failures reports the first in every configuration.

### Step 12. Evaluate benefits for language models

The [original experiment](../experiment/README.md) provides a baseline. With `o200k_base`, parameter grouping used 166 tokens versus 181, while individual expressions used 79 versus 66 for compact C. All original parameters were integers. Test mixed types and realistic programs next.

| Dimension | Comparison |
|---|---|
| Language | lamal, compact C, annotated and unannotated Python, with identical tasks and valid inputs |
| Task | Function generation, hole filling, repair, result prediction, defect detection |
| Complexity | Scalars, strings, collections, multiple modules, error handling |
| Context | Full source or signatures and contracts, with equivalent information for every language |
| lamal features | Measure keyword length, type grouping, collection operations, type hints, and decoding constraints separately |

Before runs, freeze tasks, model and tokenizer versions, generation settings, and equal repair budgets. Keep independent tests outside editable source. Define identical arithmetic bounds and observable results for C and Python. Save attempts, diagnostics, and outcomes. Do not treat repeated runs of one task as independent tasks when estimating variation.

The primary metric is total input and output tokens across all attempts, including syntax instructions and repairs, divided by solved tasks. With zero solved tasks, the value is infinite. Also report first-attempt accuracy, success within budget, time, repair count, and comprehension results. Separate initial language instruction cost from reused context.

**Done when** a reproducible report gives results by model and task type with uncertainty intervals. Claim savings only at comparable correctness. If there is no improvement, retain the negative result and investigate before changing the grammar.

### Step 13. Prepare release 1.0

- Run CI from a clean build with all examples, diagnostic cases, and `fmt` checks. Cover every operator and error code with at least one dedicated test.
- Generate valid typed trees and compare reference execution with both GCC configurations. Inject single type, name, and syntax errors. Minimize discrepancies and retain them as regression tests.
- Add multi-file import cases, Unicode and CRLF ranges, allocation failures, nested errors, and malformed JSON. Check for leaks and undefined behavior with sanitizer builds.
- Check the normative grammar, operation tables, data formats, commands, and examples against the implementation. Publish installation instructions, supported targets, and prototype migration guidance.
- Freeze language and diagnostic protocol versions. Preserve the build configuration and test the executable on a clean system with a compatible C library and no Python or GCC.

**Release criterion** All required conformance checks pass, reference runs have no unexplained discrepancies, and limitations are published. The initial 61 cases are a starting corpus. Coverage is determined by operations, diagnostics, and execution paths.

## 4. First 0.1 iteration

The original sequence for `lamal check` is retained for project history.

1. Add the package scaffold, entry points, source loading, `Span`, and a diagnostic object, with CRLF and Cyrillic tests.
2. Implement the lexer and compare tokens for `clamp` and `ratio` with the reference grammar.
3. Parse the header, `in`, `let`, `return`, `out`, and `test` into an AST without emitting C.
4. Add `int`, `bool`, and operator checking for both examples. Verify the `[26,30)` range for the invalid `true` in the protocol.
5. Add regression checks for `lamal check examples/core/clamp.la` and negative cases. Then extend syntax and formatting to the requirements of steps 1–3.

## 5. After stabilization

Consider LLVM and WebAssembly through the existing IR, stronger size constraints, specialized collections, an editor server, and an explicit effects protocol as separate proposals. File or network operations could use `step(state, response) → pair next_state request` with a reproducible log. Each extension must undergo the same semantics and token-cost evaluation.
