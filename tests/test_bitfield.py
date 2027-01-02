from __future__ import annotations

import io
import re
import sys

import pytest

from dissect.cstruct.cstruct import cstruct
from dissect.cstruct.dump import dumpstruct
from dissect.cstruct.exception import DefinitionError, WriteError
from dissect.cstruct.util import offsetof
from tests.util import source_lines, verify_compiled


def test_bitfield(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint16  a:4;
        uint16  b:4;
        uint16  c:4;
        uint16  d:4;
        uint32  e;
        uint16  f:2;
        uint16  g:3;
        uint32  h;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert len(cs.test) == 12

    buf = b"\x12\x34\xff\x00\x00\x00\x1f\x00\x01\x00\x00\x00"
    obj = cs.test(buf)

    assert obj.a == 0b10
    assert obj.b == 0b01
    assert obj.c == 0b100
    assert obj.d == 0b011
    assert obj.e == 0xFF
    assert obj.f == 0b11
    assert obj.g == 0b111
    assert obj.h == 1
    assert bytes(obj) == buf


def test_bitfield_consecutive(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint16  a:4;
        uint16  b:4;
        uint16  c:4;
        uint16  d:4;
        uint16  e:16;
        uint16  _pad1;
        uint16  f:2;
        uint16  g:3;
        uint16  h:11;
        uint16  _pad2;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert len(cs.test) == 10

    buf = b"\x12\x34\xff\x00\x00\x00\x1f\x01\x00\x00"
    obj = cs.test(buf)

    assert obj.a == 0b10
    assert obj.b == 0b01
    assert obj.c == 0b100
    assert obj.d == 0b011
    assert obj.e == 0xFF
    assert obj.f == 0b11
    assert obj.g == 0b111
    assert obj.h == 0b1000
    assert bytes(obj) == buf


def test_struct_after_bitfield(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint16  a:4;
        uint16  b:4;
        uint32  c;
        struct {
            uint32 d;
        } nested1;
        uint16  e:4;
        uint16  f:4;
        struct {
            uint32 g;
        } nested2;
        uint32  h;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert len(cs.test) == 20

    buf = b"\x12\x00\xff\x00\x00\x00\x01\x00\x00\x00\x12\x00\x02\x00\x00\x00\xfe\x00\x00\x00"
    obj = cs.test(buf)

    assert obj.a == 0b10
    assert obj.b == 0b01
    assert obj.c == 0xFF
    assert obj.nested1.d == 0x01
    assert obj.e == 0b10
    assert obj.f == 0b01
    assert obj.nested2.g == 0x02
    assert obj.h == 0xFE
    assert bytes(obj) == buf


def test_bitfield_be(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint16  a:4;
        uint16  b:4;
        uint16  c:4;
        uint16  d:4;
        uint32  e;
        uint16  f:2;
        uint16  g:3;
        uint16  h:4;
        uint32  i;
    };
    """
    cs.endian = ">"
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert len(cs.test) == 12

    buf = b"\x12\x34\x00\x00\x00\xff\x1f\x00\x00\x00\x00\x01"
    obj = cs.test(buf)

    assert obj.a == 0b01
    assert obj.b == 0b10
    assert obj.c == 0b011
    assert obj.d == 0b100
    assert obj.e == 0xFF
    assert obj.f == 0
    assert obj.g == 0b11
    assert obj.h == 0b1110
    assert obj.i == 1
    assert bytes(obj) == buf


def test_bitfield_straddle(cs: cstruct, compiled: bool) -> None:
    """Test that a bit field that doesn't fit in the bits left of a value starts a new one."""
    cdef = """
    struct test {
        uint16  a:12;
        uint16  b:12;
        uint16  c:8;
        uint32  d;
        uint16  e:2;
        uint16  f:3;
        uint32  g;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert len(cs.test) == 16

    buf = b"\xbc\x0a\xef\x0d\x12\x00\x90\x78\x56\x34\x15\x00\x44\x33\x22\x11"
    obj = cs.test(buf)

    assert obj.a == 0xABC
    assert obj.b == 0xDEF
    assert obj.c == 0x12
    assert obj.d == 0x34567890
    assert obj.e == 1
    assert obj.f == 5
    assert obj.g == 0x11223344
    assert bytes(obj) == buf

    with pytest.raises(DefinitionError, match=r"(?m)^line 1: Width of bit field a exceeds its type$"):
        cs.load("struct wide { uint8 a : 9; };", compiled=compiled)

    with pytest.raises(DefinitionError, match=r"(?m)^line 1: Width of bit field a is zero or negative$"):
        cs.load("struct empty { uint8 a : 0; };", compiled=compiled)

    with pytest.raises(DefinitionError, match=r"^Width of bit field h is zero or negative$"):
        cs.test.add_field("h", cs.int8, bits=-1)


@pytest.mark.parametrize(
    ("type_", "name"),
    [
        ("float", "float"),
        ("uleb128", "uleb128"),
        ("uint32 *", "uint32*"),
        ("inner", "inner"),
        ("void", "void"),
    ],
)
def test_bitfield_unsupported_type(cs: cstruct, compiled: bool, type_: str, name: str) -> None:
    """Test that bit fields of a type that isn't an integer, enum, flag or character are rejected."""
    cdef = f"""
    struct inner {{
        uint8   a;
    }};

    struct test {{
        {type_} a : 4;
    }};
    """

    with pytest.raises(DefinitionError, match=rf"(?m)^line 6: Bit fields of type {re.escape(name)} are unsupported$"):
        cs.load(cdef, compiled=compiled)


@pytest.mark.parametrize(
    ("endian", "expected"),
    [
        ("<", b"\x03\x00\xff\x00\x00\x00\x1f\x00"),
        (">", b"\xc0\x00\x00\x00\x00\xff\xf8\x00"),
    ],
)
def test_bitfield_write(cs: cstruct, compiled: bool, endian: str, expected: bytes) -> None:
    cdef = """
    struct test {
        uint16  a:1;
        uint16  b:1;
        uint32  c;
        uint16  d:2;
        uint16  e:3;
    };
    """
    cs.endian = endian
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test()
    obj.a = 0b1
    obj.b = 0b1
    obj.c = 0xFF
    obj.d = 0b11
    obj.e = 0b111

    assert bytes(obj) == expected


def test_bitfield_signed(cs: cstruct, compiled: bool) -> None:
    """Test that bit fields of signed types are read and written in two's complement."""
    cdef = """
    struct test {
        int8    a : 4;
        int8    b : 4;
        int16   c : 3;
        int16   d : 13;
        int24   e : 4;
    };

    enum Sign : int8 {
        MINUS = -1
    };

    struct signed_enum {
        Sign    a : 4;
        Sign    b : 4;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"\x78\xfc\xff\x0f\x00\x00"
    obj = cs.test(buf)

    assert obj.a == -8
    assert obj.b == 7
    assert obj.c == -4
    assert obj.d == -1
    assert obj.e == -1
    assert bytes(obj) == buf

    obj = cs.test(a=-1, b=0, c=3, d=-4096, e=7)
    assert bytes(obj) == b"\x0f\x03\x80\x07\x00\x00"

    buf = cs.test.dumps(obj, endian=">")
    assert buf == b"\xf0\x70\x00\x70\x00\x00"
    assert cs.test(buf, endian=">") == obj

    # Enum members are looked up by the sign extended value
    obj = cs.signed_enum(b"\xf7")
    assert obj.a == 7
    assert obj.b is cs.Sign.MINUS
    assert bytes(obj) == b"\xf7"


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"a": 16}, "Value 16 doesn't fit in an unsigned 4-bit field"),
        ({"a": -1}, "Value -1 doesn't fit in an unsigned 4-bit field"),
        ({"c": 8}, "Value 8 doesn't fit in a signed 4-bit field"),
        ({"c": -9}, "Value -9 doesn't fit in a signed 4-bit field"),
        ({"e": 16}, "Value 16 doesn't fit in an unsigned 4-bit field"),
    ],
)
def test_bitfield_write_out_of_range(cs: cstruct, compiled: bool, values: dict[str, int], message: str) -> None:
    """Test that a value that doesn't fit in its bit field can't be written, instead of changing the next field."""
    cdef = """
    enum Kind : uint8 {
        A = 16
    };

    struct test {
        uint8   a : 4;
        uint8   b : 4;
        int8    c : 4;
        int8    d : 4;
        Kind    e : 4;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    with pytest.raises(WriteError, match=rf"^Cannot write test\.{next(iter(values.keys()))}: {message}$"):
        bytes(cs.test(**values))

    with pytest.raises(WriteError, match=rf"^Cannot write test\.{next(iter(values.keys()))}: {message}$"):
        cs.test.write(io.BytesIO(), cs.test(**values))


def test_bitfield_with_enum_or_flag(cs: cstruct, compiled: bool) -> None:
    cdef = """
    flag Flag8 : uint8 {
        A = 1,
        B = 2
    };

    flag Flag16 : uint16 {
        A = 1,
        B = 2
    };

    struct test {
        uint16  a:1;
        uint16  b:1;
        Flag16  c:2;
        Flag8   d:4;
    };
    """
    cs.endian = ">"
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"\xf0\x00\x30"
    obj = cs.test(buf)

    assert obj.a == 0b1
    assert obj.b == 0b1
    assert obj.c == cs.Flag16.A | cs.Flag16.B
    assert obj.d == cs.Flag8.A | cs.Flag8.B

    assert bytes(obj) == buf

    # Plain integers are written like flag members, and become members when they're created
    obj = cs.test(a=1, b=1, c=3, d=3)
    assert type(obj.c) is cs.Flag16
    assert bytes(obj) == buf


def test_bitfield_char(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint16  a : 4;
        uint16  b : 4;
        char    c : 8;
        char    d[4];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"\x12\x00\xff\x69420"
    obj = cs.test(buf)

    assert obj.a == 0b10
    assert obj.b == 0b1
    assert obj.c == 0b11111111
    assert obj.d == b"i420"

    assert bytes(obj) == buf

    # Character bit fields are also integers when they're created
    assert type(cs.test(c=0xFF).c) is cs.uint8
    assert bytes(cs.test()) == b"\x00" * 7

    # The default of a character bit field is the integer 0
    obj.c = None
    assert bytes(obj) == b"\x12\x00\x00i420"


def test_bitfield_wchar(cs: cstruct, compiled: bool) -> None:
    """Test that ``wchar`` bit fields are read and written as ``uint16``, like ``char`` bit fields as ``uint8``."""
    cdef = """
    struct test {
        wchar   a : 4;
        wchar   b : 12;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"\x21\x43"
    obj = cs.test(buf)

    assert obj.a == 1
    assert obj.b == 0x432
    assert bytes(obj) == buf

    assert type(cs.test(a=1).a) is cs.uint16
    assert bytes(cs.test()) == b"\x00\x00"


def test_bitfield_dynamic(cs: cstruct, compiled: bool) -> None:
    cdef = """
    enum A : uint16 {
        A = 0x0
    };

    struct test {
        uint16  size : 4;
        A       b : 4;
        char    d[size];
    };
    """

    cs.load(cdef, compiled=compiled)
    assert verify_compiled(cs.test, compiled)

    buf = io.BytesIO(b"\x00\x00\xf4\x00help")
    buf.seek(2)
    obj = cs.test(buf)

    assert obj.size == 4
    assert obj.b == 0xF
    assert obj.d == b"help"

    buf.seek(2)
    assert bytes(obj) == buf.read()


@pytest.mark.parametrize("endian", ["<", ">", "!", "@", "="])
def test_compiled_bits(endian: str) -> None:
    """Test that compiled bit fields read the same values as the interpreted version."""
    cdef = """
    enum Kind : uint8 {
        A = 1,
        B = 2,
    };

    flag Mode : uint16 {
        R = 1,
        W = 2,
    };

    struct bits {
        uint8   a : 3;
        uint8   b : 5;
        int16   c : 4;
        int16   d : 12;
        Kind    e : 4;
        Kind    f : 4;
        uint32  g;
        Mode    h : 2;
        uint16  i : 6;
        uint32  j : 7;
        uint8   l;
    };

    struct charbits {
        char    a : 4;
        char    b : 4;
        uint8   c;
    };
    """
    compiled = cstruct().load(cdef)
    interpreted = cstruct().load(cdef, compiled=False)

    def values(obj: object) -> list:
        # The types of two cstruct instances are different classes, so compare their names and the values
        return [(type(value).__name__, getattr(value, "value", value)) for value in obj.__dict__.values()]

    # Character bit fields are inlined, they're read and returned as the uint8 type that the last field also uses
    lines = source_lines(compiled.charbits)
    assert [line for line in lines if line.startswith(("_bit_unit = ", "buf = ", "_value"))] == [
        "_bit_unit = _type0._read(stream, endian=endian)",
        "_value0 = _type_call(_type0, _bit_value)",
        "_value1 = _type_call(_type0, _bit_value)",
        "buf = stream.read(1)",
        "_value2 = _type_call(_type0, data[0])",
    ]
    assert type(compiled.charbits(b"\x12\x34").a) is compiled.uint8

    for name in ("bits", "charbits"):
        for buf in (bytes(range(1, 32)), b"\xff" * 32, bytes(32), bytes(range(200, 232))):
            obj = compiled.resolve(name)(buf, endian=endian)
            assert values(obj) == values(interpreted.resolve(name)(buf, endian=endian))

        for size in range(len(compiled.resolve(name))):
            with pytest.raises(EOFError, match=r"^Read \d+ bytes, but expected \d+$"):
                compiled.resolve(name)(bytes(range(1, 32))[:size], endian=endian)


def test_bitfield_after_dynamic_field(cs: cstruct, compiled: bool) -> None:
    """Test that bit fields sharing a value can be defined, read and written after a dynamic field."""
    cdef = """
    struct test {
        uint8  n;
        uint8  a[n];
        uint16 b : 4;
        uint16 c : 12;
        uint8  d;
    };

    struct test_types {
        uint8  n;
        uint8  a[n];
        uint8  b : 4;
        uint16 c : 4;
        uint16 d : 4;
        uint8  e;
    };

    struct test_fit {
        uint8  n;
        uint8  a[n];
        uint8  b : 4;
        int8   c : 2;
        uint8  d : 6;
        uint16 f : 4;
        uint8  e;
    };
    """
    cs.load(cdef, compiled=compiled)

    buf = b"\x02\x01\x02\x34\x12\x03"
    obj = cs.test(buf)

    assert obj.a == [1, 2]
    assert obj.b == 4
    assert obj.c == 0x123
    assert obj.d == 3
    assert bytes(obj) == buf

    # Types of different sizes don't share a value of the bit buffer
    assert bytes(cs.test_types(n=1, a=[2], b=3, c=4, d=5, e=6)) == b"\x01\x02\x03\x54\x00\x06"

    # Types of the same size share a value, unless the field doesn't fit in the bits that are left
    buf = b"\x02\x01\x02\x33\x2a\x05\x00\x06"
    obj = cs.test_fit(buf)

    assert obj.a == [1, 2]
    assert obj.b == 3
    assert obj.c == -1
    assert obj.d == 0x2A
    assert obj.f == 5
    assert obj.e == 6
    assert bytes(obj) == buf


def test_bitfield_same_size(cs: cstruct, compiled: bool) -> None:
    """Test that bit fields of different types with the same size share a value, like in C."""
    cdef = """
    struct test {
        char    a : 4;
        int8    b : 4;
        int8    c : 4;
        uint8   d : 4;
        uint8   e;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert len(cs.test) == 3

    # The bits of each field are signed by its own type
    buf = b"\xe1\x3f\x05"
    obj = cs.test(buf)
    assert obj.a == 1
    assert obj.b == -2
    assert obj.c == -1
    assert obj.d == 3
    assert obj.e == 5
    assert bytes(obj) == buf

    assert bytes(cs.test(a=1, b=-2, c=-1, d=3, e=5)) == buf


def test_bitfield_offset(cs: cstruct, compiled: bool) -> None:
    """Test that a bit field with its own offset starts a new value at that offset."""
    cdef = """
    struct test {
        uint16  a : 4;
    };
    """
    cs.load(cdef, compiled=compiled)
    cs.test.add_field("b", cs.uint16, bits=4, offset=8)

    assert verify_compiled(cs.test, compiled)
    assert hasattr(cs.test._write, "__source__") == compiled
    assert len(cs.test) == 10

    buf = b"\x01\x00\x00\x00\x00\x00\x00\x00\x02\x00"
    obj = cs.test(buf)

    assert obj.a == 1
    assert obj.b == 2
    assert bytes(obj) == buf


@pytest.mark.parametrize("endian", ["@", "="])
def test_bitfield_native_endian(cs: cstruct, compiled: bool, endian: str) -> None:
    """Test that bit fields of native endianness use the byte order of the system, like integers do."""
    cdef = """
    struct test {
        uint8   a : 4;
        uint8   b : 4;
        uint16  c : 4;
        uint16  d : 12;
        uint16  e;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"\x21\x43\x65\x01\x00"
    obj = cs.test(buf, endian=endian)

    assert obj == cs.test(buf, endian="<" if sys.byteorder == "little" else ">")
    assert cs.test.dumps(obj, endian=endian) == buf


def test_bitfield_in_nested_struct_write(cs: cstruct, compiled: bool) -> None:
    """Test that a nested structure that can't be inlined is written using its own ``_write`` method."""
    cdef = """
    struct nested {
        uint8   a : 4;
        uint8   b : 4;
        char    c;
    };

    struct test {
        uint8   d;
        nested  e;
        uint16  f;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    fh = io.BytesIO()
    assert cs.test.write(fh, cs.test(d=1, e=cs.nested(a=1, b=2, c=b"x"), f=3)) == 5
    assert fh.getvalue() == b"\x01\x21x\x03\x00"


@pytest.mark.parametrize(("endian", "expected"), [("<", b"\x0a\x00\x50\x07"), (">", b"\xa0\x00\x05\x07")])
def test_bitfield_unnamed(cs: cstruct, compiled: bool, endian: str, expected: bytes) -> None:
    cdef = """
    struct test {
        uint8   a:4;
        uint8   :4;
        uint8   :8;
        uint8   :4;
        uint8   b:4;
        uint8   c;
    };
    """
    cs.load(cdef, compiled=compiled)
    cs.endian = endian

    assert verify_compiled(cs.test, compiled)
    assert len(cs.test) == 4
    assert list(cs.test.__members__) == ["a", "b", "c"]
    assert offsetof(cs.test, "c") == 3

    # The values of the unnamed bits are ignored
    obj = cs.test(bytes(x | y for x, y in zip(expected, b"\x00\xff\x00\x00", strict=True)))
    assert (obj.a, obj.b, obj.c) == (10, 5, 7)
    assert "None" not in repr(obj)

    # And they're written as zeros
    assert bytes(obj) == expected
    assert cs.test(10, 5, 7).__values__ == obj.__values__


def test_bitfield_unnamed_types(cs: cstruct, compiled: bool) -> None:
    cdef = """
    enum color : uint8 { RED };

    struct test {
        unsigned int        :32;
        long long           :64;
        enum color          :4;
        uint8               a:4, :4, b:4;
        uint8               uint8;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert list(cs.test.__members__) == ["a", "b", "uint8"]
    assert len(cs.test) == 15

    # The unnamed enum bits share a storage unit with a, as they have the same size
    obj = cs.test(b"\xff" * 12 + b"\x1f\x2f\x03")
    assert (obj.a, obj.b, obj.uint8) == (1, 2, 3)
    assert bytes(obj) == b"\x00" * 12 + b"\x10\x20\x03"


def test_bitfield_unnamed_union(cs: cstruct, compiled: bool) -> None:
    cdef = """
    union test {
        uint32  :32;
        uint8   a;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert len(cs.test) == 4
    assert list(cs.test.__members__) == ["a"]
    assert cs.test(b"\x01\x02\x03\x04").a == 1
    assert bytes(cs.test(2)) == b"\x02\x00\x00\x00"


def test_bitfield_unnamed_cdef_and_dumpstruct(cs: cstruct, compiled: bool) -> None:
    cs.load("struct test { uint8 :4; uint8 b:4; uint8 c; };", compiled=compiled)

    other = cstruct().load(cs.test.cdef())
    assert other.test(b"\x50\x07").__values__ == {"b": 5, "c": 7}

    nodes = dumpstruct(cs.test(b"\x50\x07"), output="dict")["fields"]
    assert [(node["name"], node["offset"]) for node in nodes] == [("b", 0), ("c", 1)]


def test_bitfield_unnamed_zero_width(cs: cstruct) -> None:
    with pytest.raises(DefinitionError, match="is zero or negative"):
        cs.load("struct test { uint8 a:4; uint8 :0; uint8 b:4; };")
