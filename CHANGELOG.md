# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- `cs.cdef()` and `cls.cdef()` return the C definition of everything that is loaded, or of a single type.
- An `endian` argument for reading, writing and `dereference()`, e.g. `cs.uint16(b"\x00\x01", endian=">")` is 1.
- `f16`, `f32` and `f64` unpack floats, and `pf16`, `pf32` and `pf64` pack them, e.g. `f32(b"\x00\x00\x80\x3f")` is `1.0`.
- `sizeof` and `offsetof` functions, e.g. `offsetof(cs.header, "size")`. `offsetof` can also be used in expressions, and raises an error for a bit field, like in C.
- More than one name in a declaration, e.g. `uint8 *a, b[2];`, enums in structures, typedefs of enums, e.g. `typedef enum { RED } Color;`, and references to enums and flags, e.g. `enum color a;`.
- The `packed` and `aligned(n)` attributes of a structure with `align=True`, e.g. `struct a { ... } __attribute__((packed));`.
- C integer types that end with `int`, e.g. `unsigned long int`.
- The `const` and `volatile` qualifiers in fields, typedefs, `sizeof` and `offsetof`, e.g. `const char *name;`. They don't change the layout.
- A character constant in an expression is a number, e.g. `enum { A = 'a' };` gives `A` the value 97.
- Declarative syntax for structures and unions in `dissect.cstruct.declarative`, using classes with type annotations.
- `asdict()` returns the field values of a structure or union as a dict, with nested structures as dicts and arrays as lists. `asjson()` returns them as a JSON string, with bytes as base64 and enum members as numbers. `JSONEncoder` encodes structures as part of other data with `json.dumps()`.
- `sizeof` and `offsetof` in expressions accept a type name like the type of a field, e.g. `sizeof(struct header *[4])`. An argument that isn't a type name raises an `ExpressionParserError` when the expression is created.
- `dumps(obj)` returns the bytes of an instance of any type, e.g. `dumps(cs.uint16(1))` is `b"\x01\x00"`.
- `copy()` method (and `copy.copy()`) to copy a `cstruct` instance with its types, constants and settings. Changes to the copy, such as new definitions or a different endianness, don't affect the original. Enum and flag members of a copy compare and hash equal to those of the original and are instances of the original enum, e.g. `c2.Color.RED == cs.Color.RED` and `isinstance(c2.Color.RED, cs.Color)`, but they are separate objects: `c2.Color.RED is not cs.Color.RED`. A structure of a copy is a subclass of the original structure.
- `copy(endian=...)` returns a copy with that endianness, e.g. `cs.copy(endian=">").uint16(b"\x00\x01")` is 1.
- `autoskip` argument for `hexdump()` and `dumpstruct()`, which replaces a run of lines with only null bytes with a single `*`.
- `cstruct-stubgen` also generates stubs for the variables of a file, e.g. `SECTOR_SIZE: Final = 512` for `SECTOR_SIZE = 512`.

### Changed

- Setting the `endian` attribute of a `cstruct` instance accepts the same values as the `endian` argument, e.g. `cs.endian = "big"`, and raises a `ValueError` for an invalid value.
- Rename the module `dissect.cstruct.utils` to `dissect.cstruct.util`, and `dissect.cstruct.exceptions` to `dissect.cstruct.exception`.
- Assigning to an attribute of a type, e.g. `cls.size = 8`, doesn't change the type anymore. Use `cls.__size__` instead. `cs.typedefs` can't be assigned.
- The types `u8` and `u16` are `uint8` and `uint16`, like in the Linux kernel, instead of `uint64` and `uint128`. `u32`, `u64` and `u128` are new, and `u1`, `u2` and `u4` are removed.
- Definitions are parsed like C:
  - A name after a structure is a variable instead of a type, e.g. `struct a { ... } b;` no longer defines `b`. Use `typedef struct a { ... } b;`.
  - A missing semicolon after a definition or a missing comma after an enum member with a value, e.g. `A = 1`, raises a `ParserError`.
  - A named nested structure is a type like any other, so two structures with the same name raise a `DefinitionError`.
  - Each name in a typedef has its own type, e.g. `PA` in `typedef struct { ... } *PA, A;` is a pointer instead of the structure.
  - A field needs a name, unless it's a structure or union, e.g. `struct { int; };` raises a `ParserError`.
  - `#define A "10"` is the string `"10"` instead of the number 10.
  - `#elif` raises a `LexerError`, unless the whole conditional is skipped.
- An array size uses the field before it instead of a constant with the same name, e.g. `n` in `struct { uint8 n; char d[n]; }` after `#define n 3`.
- The padding of an aligned structure is relative to the start of the structure instead of the position in the stream, so it always takes `sizeof` bytes, e.g. also at offset 1 of a file.
- Remove lookups, e.g. `$name = {...}`, and `cs.lookups`.
- Remove the `deftype` argument of `load()` and `loadfile()`, and `cstruct.DEF_CSTYLE` and `cstruct.DEF_LEGACY`.
- Rename `_buf` and `_endian` attributes of `Union` to `__buf__` and `__endian__`.
- Rename the `signed` attribute of integer and LEB128 types to `__signed__`, like the other attributes of types. The `signed` property is deprecated.
- Replace `compiler.compile` and the `Compiler` class with `compiler.compile_structure`.
- The `_read`, `_read_array`, `_read_0`, `_write`, `_write_array` and `_write_0` methods of types receive the endianness as a keyword-only `endian` argument, and `context` as a keyword. `add_custom_type()` raises a `DefinitionError` for a custom type whose methods don't accept `endian`.
- Improve parsing performance:
  - Compiled structures construct objects directly and inline static nested structures, unions and bit fields.
  - Static unions are compiled too.
  - Structures are compiled on first use, which makes loading definitions faster.
  - Array types are cached, so `cs.uint32[count]` no longer creates a new class on every call.
  - Compiled structures calculate the sizes of dynamic arrays directly, instead of evaluating the expression.
  - Faster paths for parsing primitive types from bytes-like objects, enum and flag lookups and flag operators.
  - Null-terminated strings are read in chunks from seekable streams.
- Improve writing performance:
  - The compiler now generates code for writing structures and unions too! It uses a similar approach, grouping fields and writes where possible.
  - `obj.dumps()` and `obj.write()` no longer create a `functools.partial` on every access. As a result, they no longer accept a `value` argument.
- `dumpstruct` can return a tree of all fields with their offset, size and value, with `output="dict"` or `output="json"`. `dumpstruct` and `hexdump` moved from `dissect.cstruct.utils` to `dissect.cstruct.dump`.
- `dumpstruct` shows the fields of nested structures and unions, and of every element of an array of them.
- The arguments of `hexdump()` after `data` are keyword-only, e.g. `hexdump(data, offset=0x10)` instead of `hexdump(data, None, 0x10)`.
- `dumpstruct()` has a new `autoskip` argument before `output`, so pass `output` as a keyword. A positional `output`, e.g. `dumpstruct(obj, None, 0, False, "string")`, is now taken as `autoskip`, and the result is printed instead of returned.
- `hexdump()` prints with colors by default. Disable them with `pretty=False` or the `NO_COLOR` environment variable.
- Errors are subclasses of `dissect.cstruct.Error`: `DefinitionError` for invalid definitions, `ReadError` for data that can't be parsed and `WriteError` for values that can't be written. All three are also subclasses of `ValueError`.
  - A short read raises `dissect.cstruct.exception.EOFError`, which is a subclass of `Error` and of the built-in `EOFError`. This has also been made more consistent in many places, such as `wchar`, which previously raised a `UnicodeDecodeError`.
  - Arithmetic errors in expressions, such as division by zero, now raise a `ReadError`.
  - A value that can't be written raises a `WriteError` with the original error as its cause. The message names the field and index, e.g. `Cannot write s.arr[1].y: ...`.
  - A constant expression that can't be calculated during `load`, e.g. a division by zero, raises a `ParserError`.
  - A name with a dot, e.g. `#define a.b 1`, raises a `ParserError`.
  - Errors that `load` raises include the line of the definition.
  - `ArraySizeError` is removed. A value that is longer than its static array raises a `WriteError`.
  - `write()` raises a `TypeError` for an object that can't be written to, like `read()` does.
- `char` and `char` arrays no longer accept a string, when they're created or written. Encode the string to bytes first.
- Writing doesn't convert values anymore (e.g. `type.write(stream, value)`, or manually setting an attribute on a structure instance): a `char` doesn't accept an int, and `uint8` arrays don't accept bytes. Convert the value first, e.g. `cs.char(0x41)` or `cs.uint8[2](b"\x01\x02")`, or pass it as an argument when the structure is created.
- Creating a `char`, a `wchar` or an array from a value instead of from data:
  - An int creates a `char` with that byte, e.g. `cs.char(0x41)` is `b"A"`.
  - Arrays of all types with a fixed number of entries add default entries to a value with fewer entries, e.g. `cs.char[4]([0x41])` is `b"A\x00\x00\x00"`, `cs.wchar[4]("A")` is `"A\x00\x00\x00"` and `cs.uint8[4]([1])` and `cs.uleb128[4]([1])` are `[1, 0, 0, 0]`.
  - A value with more entries than the array, or more than one character for a `char` or `wchar`, raises a `ValueError`.
  - Without a value, the result is the default value, e.g. `cs.char()` is `b"\x00"` and `cs.uint8[4]()` is `[0, 0, 0, 0]`.
  - `TypeError` is raised for unsupported values.
- On Python 3.12 and newer, structure and union instances support the buffer protocol, so that e.g. `fh.write(obj)` works.
- Values that are given when a structure or union is created are converted to the types of their fields, like the type does. E.g. in `struct test { uint16 values[2]; }`, `cs.test(values=[1, 2]).values` is a `uint16[2]` and `cs.test(values=b"\x01\x00\x02\x00").values` is `[1, 2]`.
  - More bytes than a field needs raise a `ValueError`, e.g. `cs.test(values=b"\x01\x00\x02\x00\x03\x00")`.
  - Values that are set as attributes aren't converted, e.g. `cs.test().values = [1, 2]`. For performance reasons this is impractical.
- Bit fields of signed types are read and written in two's complement, e.g. `int8 a:4` reads `0xf` as `-1`.
- Bit fields are laid out like MSVC does. Bit fields of types with the same size share a storage unit, e.g. `int8 a:4; uint8 b:4;` takes one byte instead of two, and `uint8 a:4; uint8 b:6;` takes two bytes instead of raising a `DefinitionError`.

### Deprecated

- The attributes of types without underscores. Use `__cs__`, `__size__`, `__dynamic__`, `__alignment__`, `__ArrayType__`, `__type__`, `__num_entries__`, `__null_terminated__` and `__fmt__` (was `packchar`), and `__members__` (was `fields`) and `__lookup__` for structures.
- `cs.typedefs`. Use `cs.types` instead.
- `obj.dumps()` and `obj.write(fh)` on instances. Use `dumps(obj)`, `cls.dumps(obj)` and `cls.write(fh, obj)` instead.
- `BitBuffer`. Structures and unions read and write their bit fields themselves.

### Fixed

- `dumpstruct` colors the right bytes of structures with padding and unions.
- Structures and unions no longer share nested structures and arrays between their default values.
- Unions can be created with default values and read if they have doubly nested structures or nested unions.
- Writing a structure correctly returns the amount of bytes written, including padding and bit fields.
- Writing a structure raises a `WriteError` for missing attributes and for values of a nested structure field that aren't a structure, instead of writing default values.
- A surrogate pair takes up two entries of a `wchar` array, so writing it no longer writes more bytes than the size of the array.
- A `wchar` string can hold a lone surrogate, instead of raising an error for the whole structure when reading or writing it. Bytes are written back as they were stored.
- Writing more than a single character to a `char` or `wchar` raises a `WriteError`, instead of writing all of it and moving the fields after it. An empty value is padded.
- A plain integer can be written to an enum or flag field, including a bit field.
- Writing a value that doesn't fit in its bit field raises a `WriteError`, instead of changing the fields next to it.
- Bit fields of native endianness (`@` and `=`) use the byte order of the system, like integers do.
- Bit fields of a type that isn't an integer, `char`, `wchar`, enum or flag raise a `DefinitionError` when they're defined, instead of an error or wrong bytes when they're read or written.
- An `Expression` is parsed when it's created. An invalid array size that refers to a field, e.g. `char a[n +]`, raises a `ParserError` during `load`, instead of an `ExpressionParserError` on every read.
- Writing an array with a fixed number of entries of a dynamic size, e.g. `uleb128 a[4]` or an array of structures with a dynamic size, pads it to its number of entries or raises a `WriteError` if it's too long, instead of writing as many entries as the value has.
- Bit fields of a union are read and written in the first bits of the union, e.g. `union { int8 a:4; uint8 b; }` reads `0x9e` as `a = -2` instead of `-98`.
- Repeated `_` fields are written as null bytes, except for the last one, instead of with the value of the last one, e.g. `uint8 _; uint8 a; uint8 _;` writes `01 02 03` as `00 02 03`.

## [4.7] - 20-11-2025

### Changed

- Require Python 3.10 or newer.

## [4.6] - 03-09-2025

### Added

- `load` argument for `cstruct`, e.g. `cstruct(cdef)` instead of `cstruct().load(cdef)`. The other arguments are now keyword-only.
- Support for `#include`, which adds the name to `cs.includes`, and for `#ifdef`, `#ifndef`, `#else`, `#endif` and `#undef`.
- Support for a typedef with a name and a pointer, e.g. `typedef struct { ... } A, *PA;`.

### Changed

- Only store the sizes of dynamic fields. The `_sizes` and `_values` properties of `Structure` are renamed to `__sizes__` and `__values__`.

### Fixed

- Python 3.14 support.
- An array size can have a newline in it, e.g. `char a[4` and `];` on two lines.

## [4.5] - 20-05-2025

### Added

- Introduce experimental tool `cstruct-stubgen` to generate type stubs for cstruct definitions.

### Fixed

- Generated classes are now hashable.
- Suppress spurious `TypeError: Dynamic size` errors when using cstruct interactively.

## [4.4] - 03-10-2025

### Fixed

- Resolve documentation warnings.

### Changed

- Use the Ruff linter.

## [4.3] - 11-18-2024

### Fixed

- All cstruct types are now correctly default-initialized using the `__default__` member.

## [4.2] - 10-10-2024

### Fixed

- The string representation of enums now outputs the name of the constants.

## [4.1] - 10-09-2024

### Fixed

- Declaring an array of a nested struct type now works as intended.
