# lamal language · Draft specification 1.0

**Status** This is the target specification. The language is named **lamal**. Source files use the case-sensitive `.la` extension. Section 14 lists the capabilities of the [prototype](../experiment/README.md).

[Grammar](../spec/language.lark) · [Interface and diagnostics](protocol.md) · [Examples](../examples) · [Compiler plan](compiler.md)

The 0.5.0 development compiler adds fixed-width integers, floating-point values, byte sequences, enums, tuples, dictionaries and sets to the [0.4 language](release-0.4.md). The new names `i64`, `u8`, `u32`, `u64`, `f32`, `f64`, `bytes`, `enum`, `tuple`, `nth`, `dict`, `set`, `has`, `lookup`, `put`, `insert` and `remove` are reserved. Rename any older identifiers that use these names.

## 1. Purpose and scope

The language is designed for program generation, validation, and local repair by language models. Programs are compiled ahead of time into executables. Internal functions are pure, values are immutable, and input and output are explicit. Evaluation order, numeric bounds, error selection, and contract semantics are consistent across implementations.

In this document, “must” denotes a compatibility requirement. The grammar defines tree structure. This specification defines lexical constraints, static rules, and execution semantics. The [protocol](protocol.md) defines communication with tools. Any contradiction must be resolved before the corresponding release.

Each node has one syntactic form and each tree has one canonical representation. Addition, for example, has only a prefix form. Algebraically equivalent programs can have different trees. Operand order is preserved because either operand may fail first.

### Complete example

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

The result type precedes the function name. `x`, `lo`, and `hi` share one explicit type. `min hi max lo x` means the minimum of `hi` and the maximum of `lo` and `x`. The postcondition independently describes the three cases. For example, `return lo` would violate it on input `5 0 9`.

### Syntax choices

Keywords are selected primarily by their token cost in programs. One- or two-letter abbreviations are preferred when they produce measurable savings without reducing generation accuracy. In the [12-function experiment](../experiment/README.md), abbreviating words did not change the total. Familiar names such as `return`, `int`, and `test` are therefore retained without short aliases.

| Fragment | o200k_base | cl100k_base | p50k_base | Qwen2.5-Coder |
|---|---:|---:|---:|---:|
| `fn int clamp int x lo hi` | 7 | 7 | 7 | 7 |
| Repeated types: `fn int clamp int x int lo int hi` | 9 | 9 | 9 | 9 |
| `(price x y)` | 4 | 4 | 5 | 4 |
| Hypothetical syntax: `call price x y` | 4 | 4 | 4 | 4 |

Each fragment was measured separately without LF using the experiment's vocabularies. Call parentheses make the argument count locally identifiable even when the signature is unknown. Built-in operations have a known arity. Prefix notation is used because the operator constrains the following arguments in advance. In postfix notation, operands precede the operator. The effect on generation accuracy remains to be measured.

## 2. Source text

- Files use UTF-8 without a BOM. CRLF is normalized to LF before parsing. Lone CR, NUL, and invalid UTF-8 are forbidden, including in comments.
- Separators are ASCII space, tab, and LF. Outside a string, `#` starts a comment ending at LF or EOF. A comment acts as a separator. Line breaks otherwise have no special meaning. Indentation is insignificant.
- Tokens require at least one separator except adjacent to `(`, `)`, `[`, and `]`. Thus `+ x 1` is valid, while `+x 1` and `x+1` produce `E_LEX`. `-2` is one integer literal; `- 2 1` is subtraction. A dot within a qualified name belongs to the token.
- Value, field, enum member, function and module names match `[a-z][a-z0-9_]*`. Record and enum names match `[A-Z][a-zA-Z0-9]*`. Names are case-sensitive. All quoted alphabetic terminals in the grammar are reserved, including `result`, in both parts of a qualified name.
- An integer is `0` or an optional minus sign followed by decimal digits beginning with 1–9. `+1`, `01`, `-0`, and digit separators are forbidden. An unprefixed integer has type `int`. A typed literal uses the range of its explicit prefix. A literal outside its range produces `E_RANGE`.
- A floating-point literal contains a fraction, an exponent or both. Its grammar is `-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?` with at least one of the last two groups present. Examples include `-0.0`, `0.125`, `1e3` and `-2.5E-4`. Leading plus signs, `.5` and `1.` are invalid. An unprefixed floating-point literal has type `f64`.
- Strings use double quotes. Literal Unicode scalar values are allowed except U+0000–U+001F, double quote, and backslash. Exactly five escapes are supported: escaped double quote, escaped backslash, newline, carriage return, and tab. Unicode normalization is not performed.
- `?` occupies one expression during editing. It produces `E_HOLE` in a complete source file. It is syntactically invalid in a type, name, or numeric type parameter.

`E_LEX` reports invalid tokens or token boundaries. An invalid sequence of valid tokens produces `E_SYNTAX`. Excessive tree depth produces `E_DEPTH`. A type or expression tree may have at most 64 edges from its root to any descendant. Call arguments and branches belong to the expression tree. An inline annotation starts a separate type tree.

## 3. Modules and declarations

See the [library design](libraries.md) for future package support. One file `name.la` defines one module `name`. The search root is the directory of the file passed to the compiler. `use prices` imports the adjacent `prices.la`. Module names match filenames case-sensitively. Version 1.0 has no import paths, network lookup, environment search, or implicit dependency loading.

Zero or more `use` declarations come first, followed by at least one record, enum or function declaration in any order. A duplicate import produces `E_DUP`, a missing module `E_MODULE`, and an import cycle, including self-import, `E_IMPORT_CYCLE`. All functions, records and enums are visible to direct importers. Local declarations are unqualified. Imported declarations use `module.name` or `module.Type`. Transitive imports do not introduce names.

The compiler collects all function signatures, record schemas and enum declarations before checking bodies. Forward references and mutual recursion are allowed. There are no function overloads, implicit imports, global variables, or expressions evaluated at module load time. The entry point is selected at build time.

```lamal
use prices

fn int total vec prices.Item items
let vec int costs map prices.cost items
assert == len items len costs
return sum costs
out >= result 0
test [vec prices.Item (prices.Item 9 3) (prices.Item 5 1)] 32
```

[prices.la](../examples/v1/prices.la) declares `Item` and `cost`. [order.la](../examples/v1/order.la) contains the complete application.

## 4. Functions, scope, and calls

The outline uses an asterisk for repetition and square brackets for optional parts. The exact machine-readable grammar is in [language.lark](../spec/language.lark).

```text
fn ResultType name Group*
[in Condition]
( let Type name Expression | assert Condition )*
return Expression
[out Condition]
Test*
```

1. A **group** contains a type followed by one or more names. The next type begins the next group. Adjacent groups of the same type must be combined or `E_REPEAT_TYPE` is reported. `fn int f int a b bool ready int c` has four parameters in a fixed order. A parameterless function proceeds directly to its body.
2. **Names** of parameters, local values, and active pattern bindings may not repeat or shadow each other. Disjoint branches may reuse a name. Records and enums share one type namespace. Functions, fields and values have separate namespaces. A duplicate declaration in one namespace produces `E_DUP`.
3. **Scope** begins after the initializer. A `let` cannot refer to its own name. Later expressions can use parameters and earlier bindings. An unknown reference produces `E_UNKNOWN`. Scope is independent of line breaks.
4. A **call** has the form `(name arguments…)`. Both parentheses are required for zero arguments, as in `(zero)`. The signature determines arity after parsing. A mismatch produces `E_ARITY`. Arguments are positional and must have exactly the declared types. Functions cannot be used as values.
5. **Built-in operations** start with a reserved word or symbol and have known arity. Grouping parentheses, infix operators, implicit calls, assignment, and early return are absent. Each function has exactly one `return`.

```lamal
fn int zero
return 0
test 0

fn int ratio int x y
in != y 0
let int q div x y
return q
test -5 2 -2

fn int guarded int x y
return if == y 0 (zero) (ratio x y)
test 9 0 0
test 9 3 3
```

Evaluating `let int q (ratio x y)` before the `if` would change behavior when `y = 0`. All `let` initializers are evaluated eagerly, even if the binding is unused.

## 5. Type system

Every parameter, result, local binding, field, and pattern binding has an explicit type annotation. A literal's type follows from its form, a reference's type from its declaration, and an operation's type from its signature. References do not repeat annotations. All nodes are fully typed before code generation. There is no `null`, implicit conversion, dynamic dispatch, or “any” type.

In the tables, `A`, `B`, `E`, and `T` denote arbitrary concrete types. `N`, `L`, and `H` denote numeric literals. These are specification metavariables.

| Type | Values and static constraints |
|---|---|
| `int` | Signed integer from −2,147,483,648 to 2,147,483,647 |
| `i64` | Signed integer from −9,223,372,036,854,775,808 to 9,223,372,036,854,775,807 |
| `u8` | Unsigned integer from 0 to 255 |
| `u32` | Unsigned integer from 0 to 4,294,967,295 |
| `u64` | Unsigned integer from 0 to 18,446,744,073,709,551,615 |
| `f32` | Finite IEEE 754 binary32, 24 bits of significand precision |
| `f64` | Finite IEEE 754 binary64, 53 bits of significand precision |
| `bytes` | Immutable sequence of octets from 0 through 255 |
| `bool` | `true` or `false` |
| `str` | Sequence of Unicode scalar values from the decoded string literal alphabet |
| `range L H` | Integer in the inclusive interval, with `L <= H` |
| `pair A B` | Ordered pair |
| `[tuple A B …]` | Ordered product of two or more statically typed components |
| `State`, `job.State` | Member of a declared enum |
| `dict K V` | Finite mapping with one value of type `V` per distinct key of type `K` |
| `set T` | Finite collection of distinct values of type `T` |
| `opt T` | No value or one value of type `T` |
| `res T E` | Success containing `T` or expected error containing `E` |
| `array N T` | Exactly `N` elements of type `T`, with `N >= 0` |
| `vec T` | Variable-length sequence of `T` |
| `Point`, `geo.Point` | Record defined by a module |

Composite types are equal when their constructors, numeric parameters, and corresponding argument types match. Records and enums are identified by module and type name. `range 0 9`, `range 0 10`, and `int` are distinct. Invalid numeric type bounds produce `E_RANGE`. Incompatible use produces `E_TYPE`. Strings, sequences, dictionaries and sets may contain at most 2,147,483,647 elements. A larger result produces `E_SIZE`.

### Expression type inference

- For `+ a b`, both operands must have the same numeric type. The result has that type. Adding one to a `u8` requires `+ x u8 1`, and adding one to an `f32` requires `+ x f32 1`.
- For `if c a b`, `c` must be `bool` and the branches must have equal types. Even statically unreachable branches are checked.
- Function declarations and field types are resolved from the symbol table. Every occurrence of a metavariable in an operation signature must agree.
- Complete expressions are typed bottom up. The editor also propagates expected types top down. Uncertainty introduced by `?` is permitted only in the editor.

## 6. Scalar operations and branching

Here `I` stands for one of `int`, `i64`, `u8`, `u32`, or `u64`. `D` stands for any one integer or floating-point type. An integer type before an integer literal sets its width directly, so `u64 18446744073709551615` is valid. A type before another numeric expression converts its value after evaluating it. A failed conversion produces `E_OVERFLOW` at the conversion. The distinction matters for `u8 256` (static `E_RANGE`) and `u8 + 255 1` (runtime `E_OVERFLOW`). Use `wide` to convert a `range` to `int` first. Bounds, sizes, indices and repetition counts remain `int`.

```lamal
fn u64 product u32 x y
return * u64 x u64 y
test u32 4294967295 u32 2 u64 8589934590
```

| Form | Result | Rule |
|---|---|---|
| `+ x y`, `- x y`, `* x y` | `D` | Both operands have type `D`. Each result is checked for overflow |
| `div x y` | `D` | Integer division truncates toward zero. Floating-point division rounds to the operand format |
| `mod x y` | `I` | Remainder of two values of type `I`. A nonzero remainder has the sign of `x` |
| `min x y`, `max x y` | `D` | Smaller or larger of two values of type `D` |
| `< x y`, `<= x y`, `> x y`, `>= x y` | `bool` | Compare two values of the same numeric type |
| `== x y`, `!= x y` | `bool` | Structural equality or inequality of values of the same type |
| `not b`, `and a b`, `or a b` | `bool` | Boolean operands; `and` and `or` short-circuit |
| `if c x y` | `T` | Evaluate only `x` when `c` is true, otherwise only `y` |
| `bound L H N` | `range L H` | Check literal `N` at compile time; an out-of-range value produces `E_RANGE` |
| `fit L H x` | `opt range L H` | Convert an `int`; return no value if it is outside the bounds |
| `wide x` | `int` | Explicitly widen any range value |

Integer arithmetic uses mathematical integers with a bounds check at each node. A result outside its type produces `E_OVERFLOW`, including unsigned subtraction below zero. A zero divisor in `div` or `mod` produces `E_DIV_ZERO`. For both signed types, dividing the minimum value by −1 overflows and taking its remainder by −1 gives zero. For example, `div -7 3` yields `-2` and `mod -7 3` yields `-1`. The `mod` operation accepts only integers.

### Floating-point precision

The compiler rounds an explicit floating-point literal directly to its declared format. Both `f32 1` and `f32 1.0` represent one. For a literal exactly halfway between two representable values, the value with an even low significand bit wins. This **round-to-nearest, ties-to-even** rule also applies to every arithmetic node, every partial sum, integer-to-float conversions and narrowing from `f64` to `f32`. Widening an `f32` to `f64` preserves its exact value. Float-to-integer conversions truncate toward zero, then check the target bounds.

| Property | `f32` | `f64` |
|---|---|---|
| All consecutive integers through | 2²⁴ | 2⁵³ |
| Gap from 1 to the next greater value | 2⁻²³ | 2⁻⁵² |
| Smallest positive subnormal | 2⁻¹⁴⁹ | 2⁻¹⁰⁷⁴ |
| Largest finite value | (2 − 2⁻²³) × 2¹²⁷ | (2 − 2⁻⁵²) × 2¹⁰²³ |

Subnormals are retained. Results that round to zero become positive zero, including `-0.0`. Division by either spelling of zero produces `E_DIV_ZERO`, even for zero divided by zero. NaN and infinities are outside the language. A nonfinite result after rounding produces `E_RANGE` for a literal, `E_INPUT` for a JSON number or `E_OVERFLOW` during evaluation. Optimizations preserve the order of operations and every rounding step. In `+ * x y z`, the product rounds before the addition.

Equality compares the stored values exactly, including in composite values, contracts and built-in tests. For example, `+ 0.1 0.2` is `0.30000000000000004`. A contract that needs a tolerance can specify an interval explicitly. The [precision examples](../examples/v1/precision.la) illustrate exact equality and [formal verification](protocol.md#5-formal-verification).

```lamal
fn f32 rounded
return + f32 16777216 f32 1
out == result f32 16777216
test f32 16777216
```

Composite comparisons require matching variant tags, lengths and corresponding components. Sequence, tuple and code-point order matter. Dictionary and set equality ignores insertion order at every nesting level. In `and false b` and `or true b`, the right operand is not evaluated.

## 7. Named types, products and expected errors

### Enums and tuples

```lamal
enum State ready busy done

fn [tuple State bool] status State s
return [tuple s == s (State ready)]
out == nth 0 result s
test (State busy) [tuple (State busy) false]
```

An `enum` declares at least one distinct member. A repeated name in the same declaration produces `E_DUP`. The constructor `(State ready)` takes exactly one bare member name. A wrong argument count produces `E_ARITY` and an unknown member produces `E_FIELD`. The name is local to the enum. It carries no payload and ignores variables of the same name. Use `(job.State ready)` for an imported enum. Compare two values of the same enum with `==` or `!=` and branch using `if`. Members have no numeric conversions or ordering.

The type `[tuple int str bool]` and the value `[tuple 7 "a" true]` list components in the same order. Each position has its own type. Both forms require at least two components. `nth 1 t` selects the second component, here a `str`. The index must be an integer token. Negative and out-of-range indices produce static `E_RANGE`. Tuple length and component types must match exactly, and `[tuple A B]` is distinct from `pair A B`.

### Records, pairs and variants

```lamal
type Point int x y

fn int horizontal Point point
return field x point
test (Point 2 5) 2
```

`type` declares a record with at least one field. Grouping follows the parameter rules. Duplicate field names produce `E_DUP`. Cycles among record definitions, including through containers, produce `E_TYPE_CYCLE`. The constructor `(Point 2 5)` takes all fields in declaration order. `field name record` returns the named field; an unknown field produces `E_FIELD`.

| Form | Type and value |
|---|---|
| `pair a b` | `pair A B` from `a: A` and `b: B` |
| `first p`, `second p` | First or second component |
| `some x` | `opt T` containing `x: T` |
| `none T` | Empty `opt T` |
| `ok T E x` | `res T E` with `x: T` |
| `err T E y` | `res T E` with `y: E` |

Pattern matching is exhaustive. `match` evaluates its subject once and executes one branch. A bound name's annotation must match the payload type. The name is visible only in its branch. Both branches have the same result type.

```lamal
fn int pick vec int xs int i fallback
return match at xs i some int x x none fallback
test [vec int 7 8] 1 -1 8
test [vec int] 0 -1 -1

fn int unwrap res int str value
return match value ok int x x err str reason 0
test ok int str 5 5
test err int str "empty" 0
```

`err` is an ordinary value. Contract violations, overflow, and other runtime errors abort the entire call. Version 1.0 does not catch such errors. For an expected division by zero, explicitly return `err` before dividing, as in [types.la](../examples/v1/types.la).

## 8. Collections and strings

### Dictionaries and sets

```lamal
fn dict str int score dict str int d str player int points
in < len d 1000
return put d player points
out == lookup result player some points
test [dict str int "sam" 1] "sam" 3 [dict str int "sam" 3]

fn set int unique int a b
return [set int a b]
out == len result if == a b 1 2
test 5 5 [set int 5]
```

`[dict K V k1 v1 k2 v2 …]` alternates keys and values. An unmatched key produces static `E_LENGTH`. `[set T x y …]` lists elements. The type arguments are required even for empty literals such as `[dict str int]` and `[set int]`. Every key, value and element expression runs once from left to right, including overwritten entries. All updates are immutable.

| Expression | Result |
|---|---|
| `len d`, `len s` | Number of distinct keys or elements as `int` |
| `has d k`, `has s x` | `bool` indicating membership |
| `lookup d k` | `some v` for a present key or `none V` for a missing key |
| `put d k v` | `dict K V` with the new or replacement entry |
| `insert s x` | `set T` containing `x` and all previous elements |
| `remove d k`, `remove s x` | Same collection type with that key or element removed. Absence leaves it unchanged |
| `to_vec d`, `to_vec s` | `vec pair K V` or `vec T` in insertion order, suitable for `map` and `fold` |

Any concrete type can be a key or element. Matching uses `==`, including the declared rounding of floating-point keys. Two sets are equal if they have the same members. Two dictionaries are equal if they associate equal values with the same keys. For example, `[set int 2 1]` and `[set int 1 2]` compare equal, while their `to_vec` results differ.

Literals apply successive `put` or `insert` operations. An equal set element keeps the first representative. A repeated dictionary key replaces the entire entry in its original position. Removing and reinserting appends at the end. Only a new key or element can overflow the size limit. External JSON must already have unique entries, as specified in the [protocol](protocol.md). See [catalog.la](../examples/v1/catalog.la) for an example combining all four types.

### Strings and sequences

The type `bytes` holds arbitrary binary data, including zero and invalid UTF-8. Write `bytes "00ff80"` for three octets and `bytes ""` for the empty sequence. The string token in this literal must contain lowercase hexadecimal pairs with no separators. Invalid pairs produce `E_LITERAL`. A string variable cannot be converted to `bytes`. Use `bytes xs` to pack a `vec u8` or `array N u8`. Use `to_vec b` to unpack a byte sequence into `vec u8` for operations such as `map` and `fold`.

```lamal
fn bytes packet bytes body
return concat bytes "00ff" body
test bytes "0080" bytes "00ff0080"
```

`[vec int]` is an empty vector. `[array 2 str "ab" "я"]` is an array of two strings. All elements of `[vec T …]` or `[array N T …]` have the declared type. An array length mismatch produces static error `E_LENGTH`. Each element expression is evaluated once, left to right.

In the table, `S T` means `vec T` or `array N T`. The same `S` in the result preserves the container kind and array length. `f` is a function name, possibly qualified, whose full signature is checked. There are no anonymous functions or variable captures.

| Expression | Input | Result and rule |
|---|---|---|
| `len xs` | `S T`, `bytes` or `str` | `int`, number of elements, octets or Unicode scalar values |
| `at xs i` | `S T`, `int` | `opt T`, zero-based index; return `none T` if `i < 0` or `i >= len xs` |
| `at text i` | `str`, `int` | `opt str`, containing one scalar value on success |
| `at b i` | `bytes`, `int` | `opt u8`, empty for an out-of-bounds index |
| `push b x` | `bytes`, `u8` | `bytes` with one octet appended |
| `push xs x` | `vec T`, `T` | `vec T` with the element appended |
| `concat a b` | Two `vec T` values, two byte sequences or two strings | Same type, with `a` followed by `b` |
| `to_vec xs` | `array N T` | `vec T` with the same elements |
| `fix N xs` | `N >= 0`, `vec T` | `opt array N T`, successful only on an exact length match |
| `zip xs ys` | Sequences of `A` and `B` of either kind | `vec pair A B`, stopping at the shorter sequence |
| `sum xs` | `S D` | `D`, checked left-to-right addition starting at zero in the element type |
| `sort xs` | `S D` | `S D` in nondecreasing order |
| `map f xs` | `f(T) → B`, `S T` | `S B`, call `f` for each element |
| `filter f xs` | `f(T) → bool`, `S T` | `vec T`, retaining matching elements in order |
| `find f xs` | `f(T) → bool`, `S T` | `opt T`, stop at the first match |
| `fold f init xs` | `f(A,T) → A`, `A`, `S T` | `A`, left fold; return `init` for an empty sequence |
| `repeat f n init` | `f(A) → A`, `int`, `A` | `A` after `n` applications; return `init` for zero and report `E_COUNT` for negative `n` |

Ordinary operations evaluate all arguments before checking their own conditions. In particular, `repeat` evaluates `n` and then `init` before checking the sign of `n`. Collection traversal is sequential in increasing index order. Each call to `f` enforces its own contracts. The first failure stops further calls.

```lamal
fn bool positive int x
return > x 0

fn int add int acc x
return + acc x

fn int positives vec int xs
return fold add 0 filter positive xs
test [vec int -4 1 3 0] 4
test [vec int] 0
```

`len "я🙂"` yields 2. An `e` followed by a separate combining accent has length 2, while the single code point `é` has length 1. Indexing is independent of UTF-8 byte length.

## 9. Contracts and evaluation order

Call arguments are evaluated left to right. The following steps then run in order.

| Step | Available values | Action |
|---|---|---|
| Entry | Arguments | Check depth and create a call frame |
| `in` | Parameters only | False produces `E_IN` |
| `let` | Parameters and existing local bindings | Evaluate eagerly and bind the result |
| `assert` | Same scope as a `let` at this position | False produces `E_ASSERT` |
| `return` | Parameters and all preceding local bindings | Evaluate the expression once |
| `out` | Parameters and `result` only | False produces `E_OUT` |
| Exit | Validated result | Return to the caller and release the frame |

`let` and `assert` may alternate in source order. An absent `in` or `out` means no check. Each accepts one `bool` expression. Use `and` for multiple conditions and separate `assert` statements for internal invariants. Referencing `result` outside `out` produces `E_SCOPE`. Referencing a local `let` from `out` also produces `E_SCOPE`. A contract can be shared with a model alongside the header without exposing the body.

An error while evaluating a condition retains its original code. For example, `in > div x y 0` produces `E_DIV_ZERO` when `y` is zero. To reject that input through the precondition, write `in and != y 0 > div x y 0`.

Execution is single-threaded. The first error terminates evaluation, including enclosing checks. `+ div 1 0 * 2147483647 2` produces `E_DIV_ZERO`. Optimizers must preserve the code and location of the first error, eager evaluation order, and lazy branches. A well-typed operation that would fail in an unselected branch does not make the build fail.

At most 1024 user-function calls may be active. The entry point has depth 1. A call that would create frame 1025 produces `E_CALL_DEPTH` at the call site. The same rule applies in contracts and collection operations. Built-ins do not create their own frames. Tail-call optimization must preserve logical depth and postcondition order.

## 10. Tests in modules

`test` applies to the immediately preceding function. For `k` parameters, a successful test contains exactly `k` argument constants and one result constant. An error test contains `k` constants and `fails CODE`. For a parameterless function, `test 42` specifies the expected result.

```lamal
fn int checked int x y
in != y 0
assert >= x 0
return div x y
out >= result 0
test 9 2 4
test 1 0 fails E_IN
test -1 1 fails E_ASSERT
test 6 -2 fails E_OUT
```

A test constant is a numeric, Boolean, string, byte or enum literal, `bound`, or a tree of record, array, vector, tuple, dictionary, set, `pair`, `some`, `none`, `ok` and `err` constructors containing only constants. References, conversions of expressions, function calls, arbitrary operations, and `?` are forbidden. Arity is checked first (`E_ARITY`), then constant validity (`E_LITERAL`), then types. Only runtime codes listed in the [protocol](protocol.md) are allowed after `fails`.

The compiler checks tests during normal builds. `test` runs each separately with an empty call stack. Success requires structural equality of the result or an exact match of the first error code, including errors from nested calls. A mismatch produces `E_TEST`. Built-in tests do not replace external tests that the model cannot modify.

## 11. Purity and determinism

Each function observes only its arguments and explicitly named dependencies. Functions do not read environment variables, clocks, random numbers, files, or networks. There is no shared mutable state. Time, initial random-generator state, or file contents can be passed as ordinary values. A step can return updated state paired with its result.

The guarantee covers the value or first error for the same semantics version, source of every module, entry point, and typed arguments. Error locations are preserved. A working environment and sufficient resources are assumed. OS failures, external timeouts, and memory exhaustion are environmental failures and cannot count as successful `fails` tests. Bitwise reproducibility of executables is a separate build concern.

Version 1.0 excludes external calls from pure code and parallel operations with observable ordering. Basic I/O is defined by the [external wrapper](protocol.md). File and network extensions require a separate protocol with explicit requests and responses.

## 12. Canonical formatting

`fmt` prints one header declaration or body section per line, without indentation, with one space between tokens except immediately after an opening or before a closing delimiter. The file ends with one LF. Imports are consecutive in source order. One blank line separates imports from the first declaration and separates declarations from one another.

The formatter does not reorder arguments, tests, or declarations. Canonical AST representation omits comments. When formatting a file, comments remain attached to the next token, or EOF for trailing comments. Each is printed on its own line before that token, splitting a line if necessary. Whitespace within comment text is preserved. Model-facing output may use canonical text without comments and include a source map. Formatting never automatically deletes comments from the file.

## 13. Holes and local generation

`?` replaces a complete expression, including an argument subexpression. The valid prefix `return + x` is incomplete, while `return + x ?` is syntactically complete. For each hole, the editor reports its range, type constraints, available values, and signatures. Validation also runs after substitution. A model token need not coincide with a language token.

```lamal
fn int choose int x y
return if ? x y
```

The hole here requires `bool`. For `return == ? ?` in a function returning `bool`, the two holes must have the same type, but that type is unknown. The [protocol](protocol.md) defines the detailed format.

## 14. Compatibility and version scope

| Area | Prototype in `experiment/` | Target 1.0 |
|---|---|---|
| Compilation unit | One function | Module graph, calls, recursion |
| Data | `int`, `bool` | All section 5 types, including records and collections |
| Contracts | `in`, `out`, successful `test` | Also `assert`, `fails`, and restricted `out` scope |
| Numeric errors | Single `E_ARITH` | Separate codes with operation locations |
| External input | Process arguments | Typed JSON via stdin |
| Model support | Stop at the first `?` | All holes and substitution validation |
| Lexing | Space-separated tokens | Strings, delimiters, comments, exact token boundaries |

The old [clamp.la](../experiment/clamp.la) example remains valid. To migrate functions whose `out` refers to local bindings, move internal checks to `assert` and express the external result in terms of parameters. Rename identifiers that have become keywords. Use `build --report` to record the compiler version, target and optimization settings.
