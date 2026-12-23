from __future__ import annotations

from enum import Enum as StdEnum
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest

from dissect.cstruct.dump import dumps
from dissect.cstruct.exception import DefinitionError, ParserError, ResolveError
from dissect.cstruct.types.flag import Flag
from tests.util import verify_compiled

if TYPE_CHECKING:
    from dissect.cstruct.cstruct import cstruct
    from dissect.cstruct.types.enum import Enum


@pytest.fixture
def TestEnum(cs: cstruct) -> type[Enum]:
    return cs._make_enum("Test", cs.uint8, {"A": 1, "B": 2, "C": 3})


def test_enum(cs: cstruct, TestEnum: type[Enum]) -> None:
    assert issubclass(TestEnum, StdEnum)
    assert TestEnum.__cs__ is cs
    assert TestEnum.__type__ is cs.uint8
    assert TestEnum.__size__ == 1
    assert TestEnum.__alignment__ == 1

    assert TestEnum.A == 1
    assert TestEnum.B == 2
    assert TestEnum.C == 3
    assert TestEnum(1) == TestEnum.A
    assert TestEnum(2) == TestEnum.B
    assert TestEnum(3) == TestEnum.C
    assert TestEnum["A"] == TestEnum.A
    assert TestEnum["B"] == TestEnum.B
    assert TestEnum["C"] == TestEnum.C

    assert TestEnum(0) == 0
    assert TestEnum(0).name is None
    assert TestEnum(0).value == 0

    assert 0 not in TestEnum
    assert 1 in TestEnum
    assert 2 in TestEnum
    assert 3 in TestEnum
    assert 4 not in TestEnum

    assert TestEnum.A in TestEnum

    # Mixing enums is not allowed
    OtherEnum = cs._make_enum("Other", cs.uint8, {"A": 1, "B": 2, "C": 3})
    assert OtherEnum.A not in TestEnum


def test_enum_read(TestEnum: type[Enum]) -> None:
    assert TestEnum(b"\x02") == TestEnum.B


def test_enum_changing_endian(cs: cstruct) -> None:
    """Test that the endian argument is used when an enum or flag is read from data."""
    TestEnum = cs._make_enum("Test", cs.uint16, {"A": 1})
    TestFlag = cs._make_flag("TestFlag", cs.uint16, {"A": 1})

    assert TestEnum(b"\x00\x01", endian=">") == TestEnum.A
    assert TestFlag(b"\x00\x01", endian=">") == TestFlag.A


def test_enum_write(TestEnum: type[Enum]) -> None:
    assert dumps(TestEnum.B) == b"\x02"
    assert dumps(TestEnum(b"\x02")) == b"\x02"
    assert dumps(TestEnum(2)) == b"\x02"


def test_enum_array_read(TestEnum: type[Enum]) -> None:
    assert TestEnum[2](b"\x02\x03") == [TestEnum.B, TestEnum.C]
    assert TestEnum[None](b"\x02\x03\x00") == [TestEnum.B, TestEnum.C]


def test_enum_array_write(TestEnum: type[Enum]) -> None:
    assert dumps(TestEnum[2]([TestEnum.B, TestEnum.C])) == b"\x02\x03"
    assert TestEnum[None].dumps([TestEnum.B, TestEnum.C]) == b"\x02\x03\x00"
    assert dumps(TestEnum[2]([2, 3])) == b"\x02\x03"
    assert TestEnum[None].dumps([2, 3]) == b"\x02\x03\x00"


def test_enum_alias(cs: cstruct) -> None:
    AliasEnum = cs._make_enum("Test", cs.uint8, {"A": 1, "B": 2, "C": 2})

    assert AliasEnum.A == 1
    assert AliasEnum.B == 2
    assert AliasEnum.C == 2

    assert AliasEnum.A.name == "A"
    assert AliasEnum.B.name == "B"
    assert AliasEnum.C.name == "C"

    assert AliasEnum.B == AliasEnum.C

    assert dumps(AliasEnum.B) == dumps(AliasEnum.C)


def test_enum_bad_type(cs: cstruct) -> None:
    with pytest.raises(DefinitionError, match=r"^Enum can only be created from int type$"):
        cs._make_enum("Test", cs.char, {"A": 1, "B": 2, "C": 3})


@pytest.mark.parametrize("name", ["mro", "_name_", "__name__", "_missing_", "_order_"])
def test_enum_reserved_name(cs: cstruct, name: str) -> None:
    """Test that a member name that Python doesn't allow, or leaves out without an error, is an error at its line."""
    with pytest.raises(DefinitionError, match=r"^line 1: Invalid enum: "):
        cs.load(f"enum test {{ {name} = 1 }};")

    assert "test" not in cs.types


def test_enum_eof(TestEnum: type[Enum]) -> None:
    with pytest.raises(EOFError, match="Read 0 bytes, but expected 1"):
        TestEnum(b"")

    with pytest.raises(EOFError, match="Read 1 bytes, but expected 2"):
        TestEnum[2](b"\x01")

    with pytest.raises(EOFError, match="Read 0 bytes, but expected 1"):
        TestEnum[None](b"\x01")


def test_enum_same_value_different_type(cs: cstruct, compiled: bool) -> None:
    cdef = """
    enum Test16 : uint16 {
        A = 0x1,
        B = 0x2
    };

    enum Test24 : uint24 {
        A = 0x1,
        B = 0x2
    };

    enum Test32 : uint32 {
        A = 0x1,
        B = 0x2
    };
    """
    cs.load(cdef, compiled=compiled)

    obj = {
        cs.Test16.A: "Test16.A",
        cs.Test16.B: "Test16.B",
        cs.Test24.A: "Test24.A",
        cs.Test24.B: "Test24.B",
    }

    assert obj[cs.Test16.A] == "Test16.A"
    assert obj[cs.Test16(2)] == "Test16.B"
    assert obj[cs.Test24(1)] == "Test24.A"
    assert obj[cs.Test24.B] == "Test24.B"

    with pytest.raises(KeyError):
        obj[cs.Test32.A]


def test_enum_str_repr(TestEnum: type[Enum]) -> None:
    assert repr(TestEnum.A) == "<Test.A: 1>"
    assert str(TestEnum.A) == "Test.A"
    assert repr(TestEnum(69)) == "<Test: 69>"
    assert str(TestEnum(69)) == "Test.69"


def test_enum_str_repr_in_struct(cs: cstruct, compiled: bool) -> None:
    cdef = """
    enum Test16 : uint16 {
        A = 0x1,
        B = 0x2
    };

    struct test {
        Test16  a;
    };
    """
    cs.load(cdef, compiled=compiled)

    obj = cs.test(b"\x02\x00")
    assert repr(obj) == "<test a=<Test16.B: 2>>"
    assert str(obj) == "<test a=<Test16.B: 2>>"


def test_enum_struct(cs: cstruct, compiled: bool) -> None:
    cdef = """
    enum Test16 : uint16 {
        A = 0x1,
        B = 0x2
    };

    enum Test24 : uint24 {
        A = 0x1,    // comment, best one
        B = 0x2
    };

    enum Test32 : uint32 {
        A = 0x1,
        B = 0x2     // comment
    };

    struct test {
        Test16  a16;
        Test16  b16;
        Test24  a24;
        Test24  b24;
        Test32  a32;
        Test32  b32;        // this is a comment, awesome
        Test16  l[2];
    };

    struct test_term {
        Test16  null[];
    };

    struct test_expr {
        uint16  size;
        Test16  expr[size * 2];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert verify_compiled(cs.test_term, compiled)
    assert verify_compiled(cs.test_expr, compiled)

    buf = b"\x01\x00\x02\x00\x01\x00\x00\x02\x00\x00\x01\x00\x00\x00\x02\x00\x00\x00\x01\x00\x02\x00"
    obj = cs.test(buf)

    assert isinstance(obj.a16, cs.Test16)
    assert obj.a16 == cs.Test16.A
    assert isinstance(obj.b16, cs.Test16)
    assert obj.b16 == cs.Test16.B
    assert isinstance(obj.a24, cs.Test24)
    assert obj.a24 == cs.Test24.A
    assert isinstance(obj.b24, cs.Test24)
    assert obj.b24 == cs.Test24.B
    assert isinstance(obj.a32, cs.Test32)
    assert obj.a32 == cs.Test32.A
    assert isinstance(obj.b32, cs.Test32)
    assert obj.b32 == cs.Test32.B

    assert len(obj.l) == 2
    assert isinstance(obj.l[0], cs.Test16)
    assert obj.l[0] == cs.Test16.A
    assert isinstance(obj.l[1], cs.Test16)
    assert obj.l[1] == cs.Test16.B

    assert cs.Test16(1) == cs.Test16["A"]
    assert cs.Test24(2) == cs.Test24.B
    assert cs.Test16.A != cs.Test24.A

    with pytest.raises(KeyError):
        cs.Test16["C"]

    with pytest.raises(AttributeError):
        cs.Test16.C  # noqa: B018

    assert bytes(obj) == buf

    buf = b"\x01\x00\x02\x00\x00\x00"
    assert cs.test_term(buf).null == [cs.Test16.A, cs.Test16.B]
    assert bytes(cs.test_term(null=[cs.Test16.A, cs.Test16.B])) == buf

    buf = b"\x01\x00\x01\x00\x02\x00"
    assert cs.test_expr(buf).expr == [cs.Test16.A, cs.Test16.B]
    assert bytes(cs.test_expr(size=1, expr=[cs.Test16.A, cs.Test16.B])) == buf


def test_enum_comments(cs: cstruct) -> None:
    cdef = """
    enum Inline { hello=7, world, foo, bar }; // inline enum

    enum Test {
        a = 2,  // comment, 2
        b,      // comment, 3
        c       // comment, 4
    };

    enum Odd {
        a = 0,          // hello, world
        b,              // next
        c,              // next
        d = 5, e, f     // inline, from 5
        g               // next
    };
    """
    cs.load(cdef)

    assert cs.Inline.hello == 7
    assert cs.Inline.world == 8
    assert cs.Inline.foo == 9
    assert cs.Inline.bar == 10

    assert cs.Test.a == 2
    assert cs.Test.b == 3
    assert cs.Test.c == 4

    assert cs.Odd.a == 0
    assert cs.Odd.b == 1
    assert cs.Odd.c == 2

    assert cs.Odd.d == 5
    assert cs.Odd.e == 6
    assert cs.Odd.f == 7
    assert cs.Odd.g == 8

    assert cs.Test.a == cs.Test.a
    assert cs.Test.a != cs.Test.b


def test_enum_name(cs: cstruct, compiled: bool) -> None:
    cdef = """
    enum Color: uint16 {
          RED = 1,
          GREEN = 2,
          BLUE = 3,
    };

    struct Pixel {
        uint8 x;
        uint8 y;
        Color color;
        uint32 hue;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.Pixel, compiled)

    Color = cs.Color
    Pixel = cs.Pixel

    pixel = Pixel(b"\xff\x0a\x01\x00\xaa\xbb\xcc\xdd")
    assert pixel.x == 255
    assert pixel.y == 10
    assert pixel.color.name == "RED"
    assert pixel.color.value == Color.RED
    assert pixel.color.value == 1
    assert pixel.hue == 0xDDCCBBAA

    pixel = Pixel(b"\x00\x00\xff\x00\xaa\xbb\xcc\xdd")
    assert pixel.color.name is None
    assert pixel.color.value == 0xFF
    assert repr(pixel.color) == "<Color: 255>"


def test_enum_struct_write(cs: cstruct, compiled: bool) -> None:
    cdef = """
    enum Test16 : uint16 {
        A = 0x1,
        B = 0x2
    };

    enum Test24 : uint24 {
        A = 0x1,
        B = 0x2
    };

    enum Test32 : uint32 {
        A = 0x1,
        B = 0x2
    };

    struct test {
        Test16  a16;
        Test16  b16;
        Test24  a24;
        Test24  b24;
        Test32  a32;
        Test32  b32;
        Test16  list[2];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test()
    obj.a16 = cs.Test16.A
    obj.b16 = cs.Test16.B
    obj.a24 = cs.Test24.A
    obj.b24 = cs.Test24.B
    obj.a32 = cs.Test32.A
    obj.b32 = cs.Test32.B
    obj.list = [cs.Test16.A, cs.Test16.B]

    buf = b"\x01\x00\x02\x00\x01\x00\x00\x02\x00\x00\x01\x00\x00\x00\x02\x00\x00\x00\x01\x00\x02\x00"
    assert bytes(obj) == buf

    # Plain integers are written like enum members
    obj = cs.test(a16=1, b16=2, a24=1, b24=2, a32=1, b32=2, list=[1, 2])
    assert bytes(obj) == buf


def test_enum_anonymous(cs: cstruct, compiled: bool) -> None:
    cdef = """
    enum : uint16 {
          RED = 1,
          GREEN = 2,
          BLUE = 3,
    };
    """
    cs.load(cdef, compiled=compiled)

    assert cs.RED == 1
    assert cs.GREEN == 2
    assert cs.BLUE == 3

    assert cs.RED.name == "RED"
    assert cs.RED.value == 1
    assert repr(cs.RED) == "<RED: 1>"
    assert str(cs.RED) == "RED"


def test_enum_anonymous_struct(cs: cstruct, compiled: bool) -> None:
    cdef = """
    enum : uint32 {
          nElements = 4
    };

    typedef enum : uint8 {
          nTypedef = 2
    } count_t;

    struct test {
        uint32  arr[nElements];
        enum : uint8 { nField = 1 } kind;
        uint8   arr2[nTypedef + nField];
    };
    """
    cs.load(cdef, compiled=compiled)

    test = cs.test

    # Like in C, the members of an anonymous enum are constants, also in a typedef or a field
    assert len(test) == 20
    t = test(b"\xff\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x0a\x00\x00\x00\x01\x02\x03\x04")
    assert t.arr == [255, 0, 0, 10]
    assert t.arr2 == [2, 3, 4]


def test_enum_reference_own_member(cs: cstruct, compiled: bool) -> None:
    cdef = """
    enum test {
        A,
        B = A + 3,
        C
    };
    """
    cs.load(cdef, compiled=compiled)

    assert cs.test.A == 0
    assert cs.test.B == 3
    assert cs.test.C == 4


def test_enum_member_values(cs: cstruct) -> None:
    """Test that a value can refer to constants and members before it, and that a character is a number."""
    cdef = """
    #define OFFSET 6
    enum test {
        a = 1,
        b = a,
        c = b + OFFSET,
        d = 'a',
        e = 'a' + 1
    };
    """
    cs.load(cdef)

    assert {name: member.value for name, member in cs.test.__members__.items()} == {
        "a": 1,
        "b": 1,
        "c": 7,
        "d": 97,
        "e": 98,
    }

    with pytest.raises(ParserError, match=r"^line 1: Unmatched token: '\"a\"'"):
        cs.load('enum test2 { a = 1, b = "a" };')


@pytest.mark.parametrize("keyword", ["enum", "flag"])
def test_enum_reference(cs: cstruct, compiled: bool, keyword: str) -> None:
    """Test that a field, array, typedef and ``sizeof`` can refer to an enum or flag with its keyword."""
    cdef = f"""
    {keyword} color : uint8 {{ RED = 1, GREEN }};
    typedef {keyword} color color_t;

    struct test {{
        {keyword} color  a;
        {keyword} color  b[sizeof({keyword} color[2])];
        {keyword} color  c : 4;
        color_t     d : 4;
        {keyword} color  *e;
    }};
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert cs.color_t is cs.color

    obj = cs.test(b"\x01\x02\x01\x12" + bytes(8))
    assert obj.a is cs.color.RED
    assert obj.b == [cs.color.GREEN, cs.color.RED]
    assert obj.c is cs.color.GREEN
    assert obj.d is cs.color.RED

    with pytest.raises(ResolveError, match=r"^line 1: Unknown type unknown"):
        cs.load(f"struct test2 {{ {keyword} unknown a; }};")


@pytest.mark.parametrize(
    "definition", ["enum test {}", "flag test {}", "enum {}", "enum test {\n#ifdef A\nB\n#endif\n}"]
)
def test_enum_without_members(cs: cstruct, definition: str) -> None:
    """Test that an enum or flag needs at least one member, like in C."""
    line = definition.count("\n") + 1
    with pytest.raises(ParserError, match=f"^line {line}: expected at least one member"):
        cs.load(f"{definition};")

    assert "test" not in cs.types


def test_enum_attributes(cs: cstruct) -> None:
    """Test that an enum can have attributes, except ``packed``, because that changes its size."""
    cs.load("enum test { A } __attribute__((unused)); typedef enum { B } __attribute__((unused)) test2;")
    assert cs.test.__size__ == cs.test2.__size__ == 4

    with pytest.raises(
        ParserError, match=r"^line 1: a packed enum is unsupported, use e.g. 'enum name : uint8' instead"
    ):
        cs.load("typedef enum { A } __attribute__((packed)) test3;")


def test_enum_default(cs: cstruct) -> None:
    cdef = """
    enum test {
        A,
        B,
    };
    """
    cs.load(cdef)

    assert cs.test.__default__() == cs.test.A == cs.test(0)
    assert cs.test[1].__default__() == [cs.test.A]
    assert cs.test[None].__default__() == []


def test_enum_default_default(cs: cstruct) -> None:
    cdef = """
    enum test {
        default = 0,
    };

    struct test2 {
        test a;
    };
    """
    cs.load(cdef)

    assert cs.test.__default__() == cs.test.default == cs.test(0)


def test_cdef_enum(cs: cstruct) -> None:
    cs.load("enum Color : uint16 { RED = 1, GREEN = 2, BLUE = 4 };")

    assert cs.Color.cdef() == dedent(
        """\
        enum Color : uint16 {
            RED = 1,
            GREEN = 2,
            BLUE = 4,
        };"""
    )


def test_enum_call_fast_path(cs: cstruct) -> None:
    """Test that calling an enum with a value returns the right member, also for unknown values."""
    cdef = """
    enum Test : uint16 {
        A = 1,
        B = 2,
        C = 2,
    };
    """
    cs.load(cdef)

    assert cs.Test(1) is cs.Test.A
    assert cs.Test(b"\x01\x00") is cs.Test.A

    # Calling with a member returns that member, also for an alias with the same value
    assert cs.Test(cs.Test.B) is cs.Test.B
    assert cs.Test(cs.Test.C) is cs.Test.C

    assert cs.Test(1337) == cs.Test(1337)
    assert hash(cs.Test(1337)) == hash(cs.Test(1337))


def test_enum_int_type_array(cs: cstruct, compiled: bool) -> None:
    """Test that compiled structures read arrays of enums of ``Int`` types by the size of their entries."""
    cdef = """
    enum Test : uint24 {
        A, B, C
    };

    struct test {
        uint8 a;
        Test  b[2];
        uint8 c;
    };
    """
    cs.load(cdef, compiled=compiled)

    buf = b"\x01" + b"\x02\x00\x00" + b"\x09\x00\x00" + b"\x03"
    obj = cs.test(buf)

    assert obj.b == [cs.Test.C, cs.Test(9)]
    assert obj.c == 3
    assert bytes(obj) == buf


def test_enum_copy(cs: cstruct) -> None:
    """Test that members of an enum in a copy of the cstruct instance compare and hash equal to the original's."""
    cs.load("""
    enum Test : uint16 { A = 1, B = 2 };
    enum Other : uint16 { A = 1 };
    """)
    copy_a = cs.copy().Test.A
    copy_copy_a = cs.copy().copy().Test.A

    assert copy_a == cs.Test.A
    assert copy_copy_a == cs.Test.A
    assert copy_a == copy_copy_a
    assert copy_a != cs.Test.B
    assert copy_a != cs.Other.A
    assert copy_a is not cs.Test.A
    assert cs.copy().Test(1337) == cs.Test(1337)

    assert copy_a in cs.Test
    assert cs.Test.A in type(copy_a)
    assert cs.Other.A not in type(copy_a)

    assert isinstance(copy_a, cs.Test)
    assert isinstance(cs.Test.A, type(copy_a))
    assert not isinstance(cs.Other.A, type(copy_a))
    assert not isinstance(1, cs.Test)
    assert not isinstance(copy_a, Flag)

    assert hash(copy_a) == hash(cs.Test.A)
    assert {cs.Test.A: "A"}[copy_a] == "A"
    assert copy_a in {cs.Test.A}
