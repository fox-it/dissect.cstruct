from __future__ import annotations

import textwrap

import pytest

from dissect.cstruct import cstruct
from dissect.cstruct.exception import DefinitionError, LexerError, ParserError, ResolveError
from dissect.cstruct.lexer import tokenize
from dissect.cstruct.parser import CStyleParser
from dissect.cstruct.types import BaseArray, Flag, Pointer, Structure
from tests.util import verify_compiled


def test_struct(cs: cstruct, compiled: bool) -> None:
    """Test parsing of a simple struct."""
    cdef = """
    struct test {
        uint8  a;
        uint16 b;
    };

    struct test1 {
        uint8  a;
    } test2, *test3;

    struct {
        uint32 _;
    } b, c, **d;
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    assert cs.resolve("test") is cs.test
    assert cs.resolve("test1") is cs.test1

    # test2, test3, b, c and d are variable names, so they should be silently ignored
    for name in ("test2", "test3", "b", "c", "d"):
        with pytest.raises(ResolveError, match=f"Unknown type {name}"):
            cs.resolve(name)


def test_struct_variables(cs: cstruct) -> None:
    """Test that all forms of variable declarations after a struct or union definition are silently ignored."""
    cdef = """
    #define SIZE 2

    struct test {
        uint8 a;
    } b[4], *c[SIZE], d[2][3], e[];

    union test1 {
        uint8 a;
    } f;

    struct test g, *h;

    typedef uint8 test2;
    """
    cs.load(cdef)

    assert cs.resolve("test") is cs.test
    assert cs.resolve("test1") is cs.test1
    assert cs.resolve("test2") is cs.uint8

    for name in ("b", "c", "d", "e", "f", "g", "h"):
        with pytest.raises(ResolveError, match=f"Unknown type {name}"):
            cs.resolve(name)


@pytest.mark.parametrize(
    ("cdef", "match"),
    [
        # A missing semicolon before the next definition
        ("struct a { uint8 x; }\nstruct b { uint8 x; };", "line 2: expected ;, got struct"),
        ("struct a { uint8 x; }\nunion b { uint8 x; };", "line 2: expected ;, got union"),
        ("struct a { uint8 x; }\nenum b : uint8 { C };", "line 2: expected ;, got enum"),
        ("struct a { uint8 x; }\nflag b : uint8 { C };", "line 2: expected ;, got b"),
        ("struct a { uint8 x; }\ntypedef uint8 b;", "line 2: expected ;, got typedef"),
        ("struct a { uint8 x; }\n#define B 1", "line 2: expected ;, got define"),
        ("struct a { uint8 x; }\n#[nocompile]\nstruct b { uint8 x; };", "line 2: expected ;, got nocompile"),
        ("union a { uint8 x; }\ntypedef uint8 b;", "line 2: expected ;, got typedef"),
        ("struct a { uint8 x; } b\ntypedef uint8 c;", "line 2: expected ;, got typedef"),
        ("struct a { uint8 x; }", "line 1: expected ;, got end of input"),
        ("struct a { uint8 x; } b", "line 1: expected ;, got end of input"),
        # Invalid variable declarations
        ("struct a { uint8 x; } b c;", "line 1: expected ;, got c"),
        ("struct a { uint8 x; } 1;", "line 1: expected ;, got 1"),
        ("struct a { uint8 x; } , b;", "line 1: expected ;, got ,"),
        (
            "struct a { uint8 x; } b,;",
            "line 1: expected one of IDENTIFIER or SIZEOF or OFFSETOF or STRUCT or UNION or ENUM or FLAG or TYPEDEF, "
            "got ;",
        ),
        (
            "struct a { uint8 x; } *;",
            "line 1: expected one of IDENTIFIER or SIZEOF or OFFSETOF or STRUCT or UNION or ENUM or FLAG or TYPEDEF, "
            "got ;",
        ),
        ("struct a { uint8 x; } b[2;", "line 1: expected ], got end of input"),
        ("struct a { uint8 x; } b : 4;", "line 1: variables cannot have bitfields"),
    ],
)
def test_struct_invalid_variables(cs: cstruct, cdef: str, match: str) -> None:
    """Test that nothing other than variable declarations and a semicolon can follow a struct or union definition."""
    with pytest.raises(ParserError, match=match):
        cs.load(cdef)


@pytest.mark.parametrize(
    "cdef",
    [
        "struct {name} {{ uint8 a; nope b; }};",
        "struct {name} {{ uint8 a; uint8 a; }};",
        "struct {name} {{ uint8 a;",
    ],
)
@pytest.mark.parametrize("name", ["test", "types"])
def test_struct_invalid_not_registered(cs: cstruct, cdef: str, name: str) -> None:
    """Test that an invalid structure isn't registered, also if its name is an attribute of a cstruct instance."""
    with pytest.raises(DefinitionError):
        cs.load(cdef.format(name=name))

    assert name not in cs.types
    assert not hasattr(cs, "test")

    # The name can be used for another structure
    cs.load(f"struct {name} {{ uint8 a; }};")
    assert cs.resolve(name).__size__ == 1


@pytest.mark.parametrize(
    ("type_", "expected"),
    [
        ("short int", "int16"),
        ("signed short int", "int16"),
        ("unsigned short int", "uint16"),
        ("long int", "int32"),
        ("signed long int", "int32"),
        ("unsigned long int", "uint32"),
        ("long long int", "int64"),
        ("signed long long int", "int64"),
        ("unsigned long long int", "uint64"),
    ],
)
def test_integer_type_names(cs: cstruct, type_: str, expected: str) -> None:
    """Test that the names of C integer types can end with ``int``."""
    cs.load(f"struct test {{ {type_} a; {type_} *b; }};")

    assert cs.test.__members__["a"].type is cs.types[expected]
    assert cs.test.__members__["b"].type.__type__ is cs.types[expected]


def test_struct_attributes(cs: cstruct) -> None:
    """Test that GNU C attributes are allowed after a structure and its names."""
    cdef = """
    struct a {
        uint8   x;
        struct {
            uint32  z;
        } __attribute__((packed)) y;
    } __attribute__((packed)) __attribute__ ((__aligned__(4), unused)) var __attribute__((unused)), *ptr;

    typedef struct {
        uint8   x;
    } __attribute__((packed)) b, c __attribute__((packed));
    """
    cs.load(cdef)

    assert list(cs.a.__members__) == ["x", "y"]
    assert cs.a.__size__ == 5
    assert cs.b is cs.c
    assert "__attribute__" not in cs.types


def test_nested_structs(cs: cstruct, compiled: bool) -> None:
    """Test parsing of nested structs, including anonymous ones."""
    cdef = """
    struct nest {
        struct {
            uint32 b;
        } a[4];
    };

    struct also_nest {
        struct named {
            uint32 c;
        } d;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.nest, compiled)

    data = b"\x00\x00\x00\x00\x01\x00\x00\x00\x02\x00\x00\x00\x03\x00\x00\x00"
    obj = cs.nest(data)
    for i in range(4):
        assert obj.a[i].b == i

    assert cs.nest.__members__["a"].type.__name__ == "__anonymous_0__[4]"
    assert cs.nest.__members__["a"].type.__type__.__name__ == "__anonymous_0__"

    assert cs.also_nest.__members__["d"].type == cs.named


def test_preserve_comment_newlines() -> None:
    cdef = """
    // normal comment
    #define normal_anchor
    /*
     * Multi
     * line
     * comment
     */
    #define multi_anchor
    """

    tokens = tokenize(cdef)

    # Verify that comment removal preserves line numbers
    # by checking that the anchors appear on the correct lines
    for t in tokens:
        if t.value == "normal_anchor":
            assert t.line == 3
        if t.value == "multi_anchor":
            assert t.line == 9


def test_typedef_types(cs: cstruct) -> None:
    cdef = """
    typedef char uuid_t[16];
    typedef uint32 *ptr;

    struct test {
        uuid_t uuid;
        ptr ptr;
    };
    """
    cs.pointer = cs.uint8
    cs.load(cdef)

    assert issubclass(cs.uuid_t, BaseArray)
    assert cs.uuid_t(b"\x01" * 16) == b"\x01" * 16

    assert issubclass(cs.ptr, Pointer)
    assert cs.ptr(b"\x01AAAA") == 1
    assert cs.ptr(b"\x01AAAA").dereference() == 0x41414141

    obj = cs.test(b"\x01" * 16 + b"\x11AAAA")
    assert obj.uuid == b"\x01" * 16
    assert obj.ptr.dereference() == 0x41414141

    with pytest.raises(ParserError, match="line 1: typedefs cannot have bitfields"):
        cs.load("""typedef uint8 with_bits : 4;""")


def test_dynamic_substruct_size(cs: cstruct) -> None:
    cdef = """
    typedef struct {
        int32 len;
        char str[len];
    } sub;

    typedef struct {
        sub data[1];
    } test;
    """
    cs.load(cdef)

    assert cs.sub.__dynamic__
    assert cs.test.__dynamic__


def test_struct_names(cs: cstruct) -> None:
    cdef = """
    struct a {
        uint32 _;
    };

    typedef struct {
        uint32 _;
    } b;

    typedef struct c {
        uint32 _;
    } d, e;

    typedef struct {
        uint32 _;
    } *pf, f, g[2];

    typedef struct {
        uint32 _;
    } h[2];
    """
    cs.load(cdef)

    assert all(c in cs.types for c in ("a", "b", "c", "d", "e", "f", "pf", "g", "h"))

    assert cs.a.__name__ == "a"
    # For convenience, unnamed structs get the same name as their typedef if they have one
    assert cs.b.__name__ == "b"
    # These all refer to the same underlying struct
    assert cs.c.__name__ == "c"
    assert cs.d.__name__ == "c"
    assert cs.e.__name__ == "c"
    # A pointer or an array isn't the struct itself, so f names the struct, and h[2] leaves it unnamed
    assert cs.f.__name__ == "f"
    assert cs.pf.__type__ is cs.f
    assert cs.g.__type__ is cs.f
    assert cs.h.__type__.__anonymous__


def test_includes(cs: cstruct) -> None:
    cdef = """
    /* Standard libs */
    #include <stdint.h> // defines fixed data types: int8_t...
    /* user libs */
    #include "myLib.h"  // my own header

    typedef struct myStruct
    {
        char charVal[16];
    }
    """
    cs.load(cdef)

    assert cs.includes == ["<stdint.h>", "myLib.h"]
    assert cs.myStruct.__name__ == "myStruct"
    assert len(cs.myStruct.__members__) == 1
    assert cs.myStruct.__members__.get("charVal")


def test_typedef_pointer(cs: cstruct) -> None:
    cdef = """
    typedef struct _IMAGE_DATA_DIRECTORY {
        DWORD VirtualAddress;
        DWORD Size;
    } IMAGE_DATA_DIRECTORY, *PIMAGE_DATA_DIRECTORY;
    """
    cs.load(cdef)

    assert issubclass(cs._IMAGE_DATA_DIRECTORY, Structure)
    assert cs.IMAGE_DATA_DIRECTORY is cs._IMAGE_DATA_DIRECTORY
    assert issubclass(cs.PIMAGE_DATA_DIRECTORY, Pointer)
    assert cs.PIMAGE_DATA_DIRECTORY.__type__ == cs._IMAGE_DATA_DIRECTORY


def test_typedef_enum(cs: cstruct) -> None:
    cdef = """
    typedef enum {
        VAL1 = 1,
        VAL2 = 2,
        VAL3 = 4
    } test_enum;

    typedef flag {
        FLAG1 = 1
    } *ptest_flag, test_flag;
    """
    cs.load(cdef)

    # For convenience, unnamed enums and flags get the same name as their typedef, like structs
    assert cs.test_enum.__name__ == "test_enum"
    assert repr(cs.test_enum.VAL1) == "<test_enum.VAL1: 1>"
    assert cs.test_enum.VAL1 == 1
    assert cs.test_enum.VAL2 == 2
    assert cs.test_enum.VAL3 == 4

    assert cs.test_flag.__name__ == "test_flag"
    assert cs.ptest_flag.__type__ is cs.test_flag


def test_enum_flag_digit_member_name(cs: cstruct) -> None:
    # For historical reasons, we allow enum/flag member names to start with a digit, e.g. `32BIT`
    cdef = """
    enum test_enum : uint8 {
        32BIT = 1,
        64BIT = 2,
        2LAYER = 3,
        01BIT = 4,
        010 = 5,
        1UL = 6,
        0BIT = 7,
        08 = 8
    };

    flag test_flag : uint8 {
        32BIT = 1,
        64BIT = 2
    };
    """
    cs.load(cdef)

    assert cs.test_enum["32BIT"] == 1
    assert cs.test_enum["64BIT"] == 2
    # The names are kept as they are written, also if they look like a number with a suffix or an octal or binary number
    assert list(cs.test_enum.__members__) == ["32BIT", "64BIT", "2LAYER", "01BIT", "010", "1UL", "0BIT", "08"]
    assert cs.test_flag["32BIT"] == 1
    assert cs.test_flag["64BIT"] == 2


@pytest.mark.parametrize(
    ("cdef", "name"),
    [
        ("#define a.b 1", "a.b"),
        ("struct a.b { uint8 x; };", "a.b"),
        ("struct a { uint8 x.y; };", "x.y"),
        ("struct a { uint8 x; } b.c;", "b.c"),
        ("typedef uint8 a.b;", "a.b"),
        ("enum a.b { X };", "a.b"),
        ("enum a { X.Y };", "X.Y"),
        ("enum a { 1.5 };", "1.5"),
        ("enum a { 32BIT.X };", "32BIT.X"),
    ],
)
def test_name_with_dot(cs: cstruct, cdef: str, name: str) -> None:
    """Test that a name can't have a dot, which is only valid in a field path in an expression, e.g. ``hdr.size``."""
    with pytest.raises(ParserError) as exc_info:
        cs.load(cdef)
    assert str(exc_info.value) == f"line 1: name {name!r} cannot contain a dot\n  1: {cdef}"


def test_define(cs: cstruct) -> None:
    cdef = """
    #define CONST 42
    #define EXPR (1 + 2 * 3)
    #define RAW somevalue
    #define STR "hello"
    #define BYTES b"world"
    #define NULLRAW ADCRYPT\00
    #define NULLSTR "ADCRYPT\00"
    #define NULLBYTES b"ADCRYPT\00"
    #define ARBITRARYBYTES b"\x00\x01\x02"
    #define MULTILINE (1 + \\
                        2 + \\
                        3)
    #define QUOTES "'\\"a'b\\""
    #define ESCAPE "\\'\\"a'b\\"\\n"
    #define BYTES_ESCAPE b"`\\n"
    #define FUNC(x) ( x == 0 )
    #define TERNARY(x) ( x ? 1 : 0 )
    #define STR_CONCAT "say " STR
    #define BYTES_CONCAT BYTES b"!"
    #define STR_AND_NUMBER "a" CONST
    #define RAW_AND_RAW RAW RAW
    #define THÉ "tea"
    #define STR_CONCAT_UNICODE "du " THÉ
    """
    cs.load(cdef)

    assert cs.consts["CONST"] == 42
    assert cs.consts["EXPR"] == 7
    assert cs.consts["RAW"] == "somevalue"
    assert cs.consts["STR"] == "hello"
    assert cs.consts["BYTES"] == b"world"
    assert cs.consts["NULLRAW"] == "ADCRYPT\00"
    assert cs.consts["NULLSTR"] == "ADCRYPT\00"
    assert cs.consts["NULLBYTES"] == b"ADCRYPT\00"
    assert cs.consts["ARBITRARYBYTES"] == b"\x00\x01\x02"
    assert cs.consts["MULTILINE"] == 6
    assert cs.consts["QUOTES"] == "'\"a'b\""
    assert cs.consts["ESCAPE"] == "'\"a'b\"\n"
    assert cs.consts["BYTES_ESCAPE"] == b"`\n"
    # We don't evaluate function-like macros yet, so they should be stored as their raw string representation
    assert cs.consts["FUNC"] == "(x) ( x == 0 )"
    assert cs.consts["TERNARY"] == "(x) ( x ? 1 : 0 )"
    # Adjacent strings and constants that are strings are concatenated like in C
    assert cs.consts["STR_CONCAT"] == "say hello"
    assert cs.consts["BYTES_CONCAT"] == b"world!"
    assert cs.consts["STR_CONCAT_UNICODE"] == "du tea"
    # A constant that isn't a string can't be concatenated, so the value is kept as it is
    assert cs.consts["STR_AND_NUMBER"] == '"a" CONST'
    # Without a string in the value we don't know whether these are strings, they could also just be raw values
    assert cs.consts["RAW_AND_RAW"] == "RAW RAW"

    with pytest.raises(ParserError, match="line 1: cannot concatenate strings and bytes"):
        cs.load('#define MIXED "a" b"b"')


def test_define_flag_value(cs: cstruct) -> None:
    cdef = """
    flag test {
        VAL1 = 1,
        VAL2 = 2,
        VAL3 = 4
    };

    #define FLAG_VAL1 test.VAL1
    #define FLAG_VAL3 test.VAL1 | test.VAL2
    """
    cs.load(cdef)

    assert cs.consts["FLAG_VAL1"] == 1
    assert cs.consts["FLAG_VAL3"] == 3


def test_flag_name(cs: cstruct) -> None:
    """Test that ``flag`` is only a keyword at the start of a type, and can be a name everywhere else."""
    cdef = """
    #define flag 1
    #ifdef flag
    struct flag {
        unsigned int flag;
        char data[flag - 1];
    };
    #endif
    #undef flag

    typedef struct flag flag_t;

    enum names { flag, other };
    flag perms : uint8 { READ };

    struct test {
        struct flag a;
        flag perms flag;
        flag : uint8 { X } b;
        char c[sizeof(struct flag *)];
    } flag;
    """
    cs.load(cdef)

    assert cs.flag.__members__["flag"].type is cs.uint32
    assert cs.flag(b"\x03\x00\x00\x00ab").data == b"ab"
    assert cs.flag_t is cs.flag
    assert cs.names.flag == 0
    assert cs.test.__members__["a"].type is cs.flag
    assert cs.test.__members__["flag"].type is cs.perms
    assert issubclass(cs.test.__members__["b"].type, Flag)
    assert cs.test.__members__["c"].type.__size__ == 8


def test_flag_type_name(cs: cstruct) -> None:
    """Test that a type can be named ``flag``, like in f2c.h, next to flags that are defined with the keyword."""
    cdef = """
    typedef uint16 flag;
    typedef flag flag_t;
    flag perms : uint8 { READ };

    struct test {
        flag a;
        flag b[sizeof(flag)];
        flag c : 4;
        flag *d;
        flag e, f;
        flag perms g;
        flag perms *h;
    };
    """
    cs.load(cdef)

    assert cs.flag_t is cs.uint16
    assert [field.type.__name__ for field in cs.test.__fields__] == [
        "uint16",
        "uint16[2]",
        "uint16",
        "uint16*",
        "uint16",
        "uint16",
        "perms",
        "perms*",
    ]
    assert cs.test.__members__["c"].bits == 4

    with pytest.raises(ResolveError, match="line 1: Unknown type flag"):
        CStyleParser(cs.__class__()).parse("struct test { flag a; };")


def test_undef(cs: cstruct) -> None:
    cdef = """
    #define MY_CONST 42
    #undef MY_CONST
    """
    cs.load(cdef)

    assert "MY_CONST" not in cs.consts

    with pytest.raises(ParserError, match="line 1: constant 'MY_CONST' not defined"):
        cs.load("#undef MY_CONST")  # This should raise an error since MY_CONST is not defined


def test_undef_reserved_name(cs: cstruct) -> None:
    """Test that a constant with the name of an attribute of a cstruct instance can be removed."""
    cs.load("#define types 1\n#undef types")

    assert "types" not in cs.consts
    assert cs.uint8 is cs.types["uint8"]


def test_conditional_ifdef(cs: cstruct) -> None:
    cdef = """
    #define MY_CONST 42

    #ifdef MY_CONST
    struct test {
        uint32 a;
    };
    #endif
    """
    cs.load(cdef)

    assert "test" in cs.types


def test_conditional_ifndef(cs: cstruct) -> None:
    cdef = """
    #ifndef MYVAR
        #define MYVAR  (1)
    #endif
    """
    cs.load(cdef)

    assert "MYVAR" in cs.consts
    assert cs.consts["MYVAR"] == 1


def test_conditional_ifndef_guard(cs: cstruct) -> None:
    cdef = """
    /* Define Guard */
    #ifndef __MYGUARD
    #define __MYGUARD

    typedef struct myStruct
    {
        char   charVal[16];
    }
    #endif // __MYGUARD
    """
    cs.load(cdef)

    assert "__MYGUARD" in cs.consts
    assert "myStruct" in cs.types


def test_conditional_nested() -> None:
    cdef = """
    #ifndef MYSWITCH1
        #define MYVAR1 (1)
    #else
        #ifdef MYSWITCH2
            #define MYVAR1 (2)
        #else
            #define MYVAR1 (3)
        #endif
    #endif
    """
    cs = cstruct().load(cdef)

    assert "MYVAR1" in cs.consts
    assert cs.consts["MYVAR1"] == 1

    cs = cstruct().load("#define MYSWITCH1")

    assert "MYSWITCH1" in cs.consts

    cs.load(cdef)

    assert "MYVAR1" in cs.consts
    assert cs.consts["MYVAR1"] == 3


def test_conditional_skipped_text(cs: cstruct) -> None:
    """Test that a skipped branch can hold any text, and that directives in its comments and strings don't end it."""
    cdef = """
    #ifdef __KERNEL__
    #error don't include this, use $other
    #if defined(A) && B > 1
    #elif C
    #else
    #endif
    int f(void) { return a->b; }
    /*
    #endif
    */
    char *s = "/*";  // it's /*
    /* c */ # /* c */\f else
    struct test {
        uint8 a;
    #ifdef __KERNEL__
        spinlock_t lock @;
    #endif
        uint8 b;
    };
    #endif
    """
    cs.load(cdef)

    assert list(cs.test.__members__) == ["a", "b"]


def test_conditional_in_struct(cs: cstruct) -> None:
    cdef = """
    struct t_bitfield {
        union {
            struct {
                uint32_t bit0:1;
                uint32_t bit1:1;
                #ifdef MYSWT
                uint32_t bit2:1;
                #endif
            } fval;
            uint32_t bits;
        };
    };
    """
    cs.load(cdef)

    assert "t_bitfield" in cs.types
    assert "fval" in cs.t_bitfield.__members__
    assert "bit0" in cs.t_bitfield.__members__["fval"].type.__members__
    assert "bit1" in cs.t_bitfield.__members__["fval"].type.__members__
    assert "bit2" not in cs.t_bitfield.__members__["fval"].type.__members__


def test_conditional_in_enum(cs: cstruct) -> None:
    """Test that a directive ends the value of an enum member without a comma, like in C."""
    cdef = """
    #define HAS_B
    enum test {
        A,
        #ifdef HAS_B
        B = 5
        #else
        B = 6
        #endif
    };
    """
    cs.load(cdef)

    assert cs.test.B == 5


def test_conditional_parsing_error(cs: cstruct) -> None:
    cdef = """
    #ifndef __HELP
    #define __HELP
    #endif
    struct test {
        uint32 a;
    };
    #endif
    """
    with pytest.raises(ParserError, match="line 8: #endif without matching #ifdef/#ifndef"):
        cs.load(cdef)

    cdef = """
    #ifndef __HELP
    #define __HELP
    struct test {
        uint32 a;
    };
    """
    with pytest.raises(ParserError, match="line 2: unclosed conditional statement"):
        cs.load(cdef)

    # The line numbers after a skipped branch are correct
    with pytest.raises(LexerError, match="line 4: unexpected character '@'"):
        cs.load("#ifdef A\n@\n#endif\n@")

    with pytest.raises(LexerError, match="line 2: unterminated comment"):
        cs.load("#ifdef A\n/* c\n#endif")

    # A condition can't be evaluated, so the branches after it are an error instead of being skipped
    with pytest.raises(LexerError, match="line 3: unknown preprocessor directive '#elif'"):
        cs.load("#ifdef A\n@\n#elif B\n#endif")

    with pytest.raises(ParserError, match="line 1: expected IDENTIFIER, got ifdef"):
        cs.load("typedef #ifdef A\n#endif")

    with pytest.raises(ParserError, match="line 1: unclosed opening bracket"):
        cs.load("struct test2 { uint8 a[(1\n#ifdef A\n)]; };")


def test_multiple_declarators(cs: cstruct) -> None:
    """Test parsing of multiple declarators in a single struct field declaration."""
    cdef = """
    struct test {
        uint32 a, b, c;
        struct { uint8 _; } d, e;
        char *f, *g, h;
        uint16 i[2], j;
    };
    """
    cs.load(cdef)

    assert "test" in cs.types
    assert all(field in cs.test.__members__ for field in ("a", "b", "c", "d", "e"))
    assert cs.test.__members__["a"].type == cs.uint32
    assert cs.test.__members__["b"].type == cs.uint32
    assert cs.test.__members__["c"].type == cs.uint32
    assert cs.test.__members__["d"].type.__name__ == "__anonymous_0__"
    assert cs.test.__members__["e"].type is cs.test.__members__["d"].type

    # Each name starts from the type at the start of the line, like in C
    assert cs.test.__members__["f"].type.__name__ == "char*"
    assert cs.test.__members__["g"].type.__name__ == "char*"
    assert cs.test.__members__["h"].type is cs.char
    assert cs.test.__members__["i"].type.__name__ == "uint16[2]"
    assert cs.test.__members__["j"].type is cs.uint16

    # Another name has to follow a comma
    with pytest.raises(ParserError, match=r"line 1: expected one of .*, got ;"):
        cs.load("struct test2 { uint8 a,; };")


def test_enum_definition_in_struct(cs: cstruct, compiled: bool) -> None:
    """Test that an enum or flag that is only defined in a structure isn't a field, like in C."""
    cdef = """
    struct test {
        enum kind : uint16 { A = 1 };
        flag perms : uint8 { READ };
        enum { SIZE = 2 };
        enum { OTHER };
        uint8   a[SIZE];
        kind    b;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert list(cs.test.__members__) == ["a", "b"]
    assert cs.test.__size__ == 4
    assert "perms" in cs.types

    obj = cs.test(b"\x01\x02\x01\x00")
    assert obj.a == [1, 2]
    assert obj.b is cs.kind.A


@pytest.mark.parametrize("type_", ["uint8", "kind", "enum kind", "array"])
def test_field_without_name(cs: cstruct, type_: str) -> None:
    """Test that a field without a name is an error, unless it's a structure or union."""
    cs.load("enum kind : uint8 { A }; typedef uint8 array[2];")

    with pytest.raises(ParserError, match=r"^line 1: expected one of .*, got ;"):
        cs.load(f"struct test {{ {type_}; uint8 a; }};")


def test_config_flags(cs: cstruct) -> None:
    """Test that we parse configuration flag directives correctly."""
    cdef = """
    #[a, b, c]
    """
    parser = CStyleParser(cs)
    parser.parse(cdef)

    assert parser._flags == ["a", "b", "c"]


def test_preprocessor_in_struct_body(cs: cstruct) -> None:
    """Test #define, #ifdef, #ifndef, #else, and #undef inside struct bodies."""
    cdef = """
    struct test {
        #define VERSION 2

        uint32 always_present;

        #ifdef VERSION
        uint16 version;
        #endif

        #ifndef EXTRA
        uint8 basic;
        #else
        uint32 extra;
        #endif

        #define EXTRA
        #ifdef EXTRA
        uint64 bonus;
        #endif

        #undef EXTRA
        #ifdef EXTRA
        uint32 should_not_exist;
        #endif
    };
    """
    cs.load(cdef)

    assert cs.consts["VERSION"] == 2
    assert "always_present" in cs.test.__members__
    assert "version" in cs.test.__members__
    assert "basic" in cs.test.__members__
    assert "extra" not in cs.test.__members__
    assert "bonus" in cs.test.__members__
    assert "should_not_exist" not in cs.test.__members__

    assert cs.test.__members__["always_present"].type == cs.uint32
    assert cs.test.__members__["version"].type == cs.uint16
    assert cs.test.__members__["basic"].type == cs.uint8
    assert cs.test.__members__["bonus"].type == cs.uint64


def test_preprocessor_define_from_enum_in_struct(cs: cstruct) -> None:
    """Test #define referencing enum values used for conditional fields and array sizes."""
    cdef = """
    enum protocol : uint8 {
        TCP = 6,
        UDP = 17
    };

    #define PROTO protocol.TCP
    #define HAS_OPTIONS 1
    #define HEADER_LEN 4

    struct packet {
        uint8 type;

        #ifdef HAS_OPTIONS
        uint32 options[HEADER_LEN];

        enum flags : uint16 {
            SYN = 1,
            ACK = 2,
            FIN = 4
        };

        #define FLAG_SYNACK flags.SYN | flags.ACK
        #define FLAG_BIG flags.PSH | YOMOMMA

        #ifndef NO_PAYLOAD
        #ifdef HAS_OPTIONS
        uint8 payload[20];
        #else
        uint8 payload[4];
        #endif
        #endif

        #endif

        uint16 checksum;
    };
    """
    cs.load(cdef)

    assert cs.consts["PROTO"] == 6
    assert cs.consts["FLAG_SYNACK"] == 3
    assert cs.consts["FLAG_BIG"] == "flags.PSH | YOMOMMA"

    assert "type" in cs.packet.__members__
    assert "options" in cs.packet.__members__
    assert "payload" in cs.packet.__members__
    assert "checksum" in cs.packet.__members__

    assert cs.packet.__members__["options"].type.__num_entries__ == 4
    assert cs.packet.__members__["payload"].type.__num_entries__ == 20


@pytest.mark.parametrize(
    ("cdef", "message"),
    [
        (
            """
            struct test {
                uint8 a;
                char  b[N];
            };
            """,
            """\
            line 4: Identifier 'N' does not resolve to an integer
              2: struct test {
              3:     uint8 a;
              4:     char  b[N];
            """,
        ),
        (
            """
            struct test {
                uint8 a;
                char  b[4 4];
            };
            """,
            """\
            line 4: Invalid expression: too many operands
              2: struct test {
              3:     uint8 a;
              4:     char  b[4 4];
            """,
        ),
        (
            """
            struct test {
                uint8 a;
                uint8 b : 1.5;
            };
            """,
            """\
            line 4: expected an integer bit field width, got 1.5
              2: struct test {
              3:     uint8 a;
              4:     uint8 b : 1.5;
            """,
        ),
        (
            """
            struct test {
                uint8 a;
                char  b[2x];
            };
            """,
            """\
            line 4: invalid number '2x'
              2: struct test {
              3:     uint8 a;
              4:     char  b[2x];
            """,
        ),
        (
            # The size refers to a field, so it can't be evaluated until the structure is read
            """
            struct test {
                uint8 n;
                char  a[n +];
            };
            """,
            """\
            line 4: Invalid expression: not enough operands
              2: struct test {
              3:     uint8 n;
              4:     char  a[n +];
            """,
        ),
        (
            """
            enum test : uint8 {
                A = 1,
                B = A +,
                C
            };
            """,
            """\
            line 4: Invalid expression: not enough operands
              2: enum test : uint8 {
              3:     A = 1,
              4:     B = A +,
            """,
        ),
        (
            """
            enum test : uint8 {
                A = 1,
                B = ,
                C
            };
            """,
            """\
            line 4: expected an expression
              2: enum test : uint8 {
              3:     A = 1,
              4:     B = ,
            """,
        ),
        (
            """
            struct dynamic {
                uint8 n;
                char  a[n];
            };
            struct test {
                char  b[sizeof(dynamic)];
            };
            """,
            """\
            line 7: Type 'dynamic' has a dynamic size
              5: };
              6: struct test {
              7:     char  b[sizeof(dynamic)];
            """,
        ),
        (
            """
            struct inner {
                uint8 a;
            };
            enum test : uint8 {
                A = offsetof(inner, b)
            };
            """,
            """\
            line 6: Structure 'inner' does not have a field named 'b'
              4: };
              5: enum test : uint8 {
              6:     A = offsetof(inner, b)
            """,
        ),
        (
            """
            struct dynamic {
                uint8 n;
                char  a[n];
            };
            #define SIZE sizeof(dynamic)
            """,
            """\
            line 6: Type 'dynamic' has a dynamic size
              4:     char  a[n];
              5: };
              6: #define SIZE sizeof(dynamic)
            """,
        ),
        (
            """
            struct inner {
                uint8 a;
            };
            #define OFFSET offsetof(inner, b)
            """,
            """\
            line 5: Structure 'inner' does not have a field named 'b'
              3:     uint8 a;
              4: };
              5: #define OFFSET offsetof(inner, b)
            """,
        ),
    ],
)
def test_expression_invalid(cs: cstruct, cdef: str, message: str) -> None:
    """Test that an invalid constant, array size, enum value or bit field width is an error at its line."""
    cs.load("#define N LENGTH")

    with pytest.raises(ParserError) as exc_info:
        cs.load(textwrap.dedent(cdef))
    assert str(exc_info.value) == textwrap.dedent(message.rstrip())


@pytest.mark.parametrize(
    ("cdef", "line"),
    [
        ("#define A 1\n#define B (A / 0)", 2),
        ("struct test {\n    char a[1 << -1];\n};", 2),
        ("enum test : uint8 {\n    A = 1,\n    B = A % 0\n};", 3),
    ],
)
def test_expression_arithmetic_error(cs: cstruct, cdef: str, line: int) -> None:
    """Test that a constant expression that fails to calculate, e.g. a division by zero, is an error at its line."""
    # The rest of the message is the error of Python, which differs per version
    with pytest.raises(ParserError, match=f"^line {line}: "):
        cs.load(cdef)


@pytest.mark.parametrize(
    ("cdef", "line"),
    [
        ("struct test {\n    char a[offsetof(unknown, b)];\n};", 2),
        ("enum test : uint8 {\n    A = 1,\n    B = sizeof(unknown)\n};", 3),
    ],
)
def test_expression_unknown_type(cs: cstruct, cdef: str, line: int) -> None:
    """Test that a constant expression with an unknown type raises a ``ResolveError`` at its line."""
    with pytest.raises(ResolveError, match=f"(?m)^line {line}: Unknown type unknown$"):
        cs.load(cdef)


def test_error_context(cs: cstruct) -> None:
    """Test the context window around errors: 1 line before, the error line, up to 2 lines after."""
    # Error on line 1: no preceding lines available; shows lines 1, 2, 3
    src = "69\n#define A 1\n#define B 2\n#define C 3"
    with pytest.raises(ParserError, match="line 1:") as exc_info:
        cs.load(src)
    assert str(exc_info.value) == textwrap.dedent(
        """\
        line 1: unexpected token '69'
          1: 69
        """.rstrip()
    )

    # Error on line 3: shows 2 lines of preceding context plus the error line
    src = "#define A 1\n#define B 2\n69\n#define C 3\n#define D 4\n#define E 5"
    with pytest.raises(ParserError, match="line 3:") as exc_info:
        cs.load(src)
    assert str(exc_info.value) == textwrap.dedent(
        """\
        line 3: unexpected token '69'
          1: #define A 1
          2: #define B 2
          3: 69
        """.rstrip()
    )

    # A line continuation is a line too, like in C, so the error is on line 4, which shows the joined lines
    src = "#define A \\\n    1\nstruct a {\n    uint8 x.y;\n};"
    with pytest.raises(ParserError, match="line 4:") as exc_info:
        cs.load(src)
    assert str(exc_info.value) == "line 4: name 'x.y' cannot contain a dot\n  2: \n  3: struct a {\n  4:     uint8 x.y;"


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (r'"C:\Users"', r"truncated \UXXXXXXXX escape"),
        (r'b"\u1234"', "ordinal not in range(256)"),
    ],
)
def test_define_invalid_escape(cs: cstruct, value: str, message: str) -> None:
    """Test that an invalid escape sequence in a string is an error at its line."""
    with pytest.raises(ParserError) as exc_info:
        cs.load(f"#define A 1\n#define B {value}")
    assert str(exc_info.value) == f"line 2: invalid string {value}: {message}\n  1: #define A 1\n  2: #define B {value}"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # A comment is replaced by a space, after which the value continues
        ("data /* c */", "data"),
        ("a/* c */b", "a b"),
        ("data /* c\n#define C 3\n d */", "data"),
        ("data // c", "data"),
        ("1 // it's", 1),
        ("http://x", "http:"),
        ("1 /* c\n d */ + 2", 3),
        ("/* c\n d */ 1", 1),
        ("/* c */", ""),
        # Comments after and in strings
        ('"a" /* c\n d */', "a"),
        ('"a" // it\'s "b"', "a"),
        ("'b' /* c\n d */", "b"),
        ('b"c" // c', b"c"),
        ("b'd' /* c */", b"d"),
        ('"\\"f\\"" // c', '"f"'),
        ('"it\'s /* c */ // d"', "it's /* c */ // d"),
        # Escapes and spaces in strings
        ('"a\\\\"', "a\\"),
        ('"a   b"', "a   b"),
        ('b"\\xff"', b"\xff"),
        # Other characters stay as they are in strings, and are UTF-8 in bytes, like in C
        ('"thé 日本"', "thé 日本"),
        ('b"thé"', b"th\xc3\xa9"),
        ('"\\xe9\\u65e5"', "é日"),
        # Line continuations are joined first
        ('"a\\\nb"', "ab"),
        ("1 /* c */ + \\\n 2", 3),
        ('"a" // c \\\n "b"', "a"),
        ("1 + \\\r\n 2\r", 3),
        # Adjacent strings are concatenated
        ('"bar" /* c */ \\\n "zomg"', "barzomg"),
        # CRLF line endings
        ('"a"\r', "a"),
        ("data\r", "data"),
        # Anything that isn't only strings is kept as it is, like other macro-like constants
        ('"a" + 1', '"a" + 1'),
        ("1.2.3", "1.2.3"),
        ("1.5f", "1.5f"),
        ("10ms", "10ms"),
        ("sizeof(struct later)", "sizeof(struct later)"),
    ],
)
def test_define_value(cs: cstruct, value: str, expected: int | str | bytes) -> None:
    """Test that the value of a ``#define`` follows the rules of C for comments, continuations and strings."""
    cs.load(f"#define A {value}\n#define B 2\n")

    assert cs.consts["A"] == expected
    assert cs.consts["B"] == 2
    assert "C" not in cs.consts


@pytest.mark.parametrize(
    ("qualified", "plain"),
    [
        ("const uint8 a;", "uint8 a;"),
        ("uint8 const a;", "uint8 a;"),
        ("volatile const uint32 a;", "uint32 a;"),
        ("unsigned const long int a;", "unsigned long int a;"),
        ("const char *a;", "char *a;"),
        ("char const * const a, * volatile *b;", "char *a, **b;"),
        ("const uint16 a[2], b : 4;", "uint16 a[2], b : 4;"),
        ("const struct { uint8 x; } a;", "struct { uint8 x; } a;"),
        ("struct { uint8 x; } const a;", "struct { uint8 x; } a;"),
        # A word that no name follows is the name itself
        ("uint8 const;", "uint8 const;"),
        ("uint8 *volatile;", "uint8 *volatile;"),
        ("const uint8 const, volatile;", "uint8 const, volatile;"),
    ],
)
def test_type_qualifiers(cs: cstruct, qualified: str, plain: str) -> None:
    """Test that ``const`` and ``volatile`` don't change the fields or the layout."""
    cs.load(f"struct test {{ {qualified} }};")
    cs.load(f"struct expected {{ {plain} }};")

    assert [field.name for field in cs.test.__fields__] == [field.name for field in cs.expected.__fields__]
    assert len(cs.test) == len(cs.expected)

    data = bytes(range(1, len(cs.expected) + 1))
    assert cs.test.dumps(cs.test(data)) == cs.expected.dumps(cs.expected(data))


def test_type_qualifiers_typedef_and_sizeof(cs: cstruct) -> None:
    """Test ``const`` and ``volatile`` in a typedef and in ``sizeof``."""
    cs.load("""
    typedef const char *PCSTR;
    typedef uint32 const DWORD_C;
    #define A sizeof(const uint32)
    #define B sizeof(char const * const [2])
    """)

    assert issubclass(cs.PCSTR, Pointer)
    assert cs.PCSTR.__type__ is cs.char
    assert cs.DWORD_C is cs.uint32
    assert cs.consts["A"] == 4
    assert cs.consts["B"] == 2 * len(cs.pointer)
