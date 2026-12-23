from __future__ import annotations

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from dissect.cstruct.exception import ParserError
from tests.util import verify_compiled

if TYPE_CHECKING:
    from dissect.cstruct import cstruct


def test_align_struct(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint32  a;  // 0x00
        uint64  b;  // 0x08
        uint16  c;  // 0x10
        uint32  d;  // 0x14
        uint8   e;  // 0x18
        uint16  f;  // 0x1a
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)

    fields = cs.test.__fields__
    assert cs.test.__align__
    assert cs.test.__alignment__ == 8
    assert len(cs.test) == 32
    assert fields[0].offset == 0x00
    assert fields[1].offset == 0x08
    assert fields[2].offset == 0x10
    assert fields[3].offset == 0x14
    assert fields[4].offset == 0x18
    assert fields[5].offset == 0x1A

    buf = """
        00 00 00 00 00 00 00 00  08 00 00 00 00 00 00 00
        10 00 00 00 14 00 00 00  18 00 1a 00 00 00 00 00
    """
    buf = bytes.fromhex(buf)
    fh = BytesIO(buf)

    obj = cs.test(fh)
    assert fh.tell() == 32

    for name, value in obj.__values__.items():
        assert cs.test.__members__[name].offset == value

    assert bytes(obj) == buf


def test_align_union(cs: cstruct) -> None:
    cdef = """
    union test {
        uint32  a;
        uint64  b;
    };
    """
    cs.load(cdef, align=True)

    assert cs.test.__align__
    assert cs.test.__alignment__ == 8
    assert len(cs.test) == 8

    buf = """
        00 00 00 01 00 00 00 02
    """
    buf = bytes.fromhex(buf)
    fh = BytesIO(buf)

    obj = cs.test(fh)
    assert fh.tell() == 8
    assert obj.a == 0x01000000
    assert obj.b == 0x0200000001000000

    assert bytes(obj) == buf


def test_align_union_tail(cs: cstruct) -> None:
    cdef = """
    union test {
        uint64 a;
        uint32 b[3];
    };
    """
    cs.load(cdef, align=True)

    assert cs.test.__align__
    assert cs.test.__alignment__ == 8
    assert len(cs.test) == 16


def test_align_array(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint32  a;      // 0x00
        uint64  b[4];   // 0x08
        uint16  c;      // 0x28
        uint32  d[2];   // 0x2c
        uint64  e;      // 0x38
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)

    fields = cs.test.__fields__
    assert cs.test.__align__
    assert cs.test.__alignment__ == 8
    assert len(cs.test) == 64
    assert fields[0].offset == 0x00
    assert fields[1].offset == 0x08
    assert fields[2].offset == 0x28
    assert fields[3].offset == 0x2C
    assert fields[4].offset == 0x38

    buf = """
        00 00 00 00 00 00 00 00  08 00 00 00 00 00 00 00
        10 00 00 00 00 00 00 00  18 00 00 00 00 00 00 00
        20 00 00 00 00 00 00 00  28 00 00 00 2c 00 00 00
        30 00 00 00 00 00 00 00  38 00 00 00 00 00 00 00
    """
    buf = bytes.fromhex(buf)

    obj = cs.test(buf)

    assert obj.a == 0x00
    assert obj.b == [0x08, 0x10, 0x18, 0x20]
    assert obj.c == 0x28
    assert obj.d == [0x2C, 0x30]
    assert obj.e == 0x38

    assert bytes(obj) == buf


def test_align_struct_array(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint32  a;      // 0x00
        uint64  b;      // 0x08
    };

    struct array {
        test    a[4];
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)
    assert verify_compiled(cs.array, compiled)

    fields = cs.test.__fields__
    assert cs.test.__align__
    assert cs.test.__alignment__ == 8
    assert len(cs.test) == 16
    assert fields[0].offset == 0x00
    assert fields[1].offset == 0x08

    buf = """
        00 00 00 00 00 00 00 00  08 00 00 00 00 00 00 00
        10 00 00 00 00 00 00 00  18 00 00 00 00 00 00 00
        20 00 00 00 00 00 00 00  28 00 00 00 00 00 00 00
        30 00 00 00 00 00 00 00  38 00 00 00 00 00 00 00
    """
    buf = bytes.fromhex(buf)

    obj = cs.array(buf)

    assert obj.a[0].a == 0x00
    assert obj.a[0].b == 0x08
    assert obj.a[1].a == 0x10
    assert obj.a[1].b == 0x18
    assert obj.a[2].a == 0x20
    assert obj.a[2].b == 0x28
    assert obj.a[3].a == 0x30
    assert obj.a[3].b == 0x38

    assert bytes(obj) == buf


def test_align_dynamic(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint8   a;      // 0x00 (value is 6 in test case)
        uint16  b[a];   // 0x02
        uint32  c;      // 0x?? (0x10 in test case)
        uint64  d;      // 0x?? (0x18 in test case)
        uint8   e;      // 0x?? (0x20, value is 2 in test case)
        uint32  f[e];   // 0x?? (0x24 in test case)
        uint64  g;      // 0x?? (0x30 in test case)
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)

    fields = cs.test.__fields__
    assert fields[0].offset == 0
    assert fields[1].offset == 2
    assert fields[2].offset is None
    assert fields[3].offset is None
    assert fields[4].offset is None
    assert fields[5].offset is None
    assert fields[6].offset is None

    buf = """
        06 00 02 00 04 00 06 00  08 00 0a 00 0c 00 00 00
        10 00 00 00 00 00 00 00  18 00 00 00 00 00 00 00
        02 00 00 00 24 00 00 00  28 00 00 00 00 00 00 00
        30 00 00 00 00 00 00 00
    """
    buf = bytes.fromhex(buf)
    obj = cs.test(buf)

    assert obj.a == 0x06
    assert obj.b == [0x02, 0x04, 0x06, 0x08, 0x0A, 0x0C]
    assert obj.c == 0x10
    assert obj.d == 0x18
    assert obj.e == 0x02
    assert obj.f == [0x24, 0x28]
    assert obj.g == 0x30

    assert bytes(obj) == buf


def test_align_nested_struct(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint32  a;      // 0x00
        struct {
            uint64  b;  // 0x08
            uint32  c;  // 0x10
        } nested;
        uint64  d;      // 0x18
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)

    fields = cs.test.__fields__
    assert fields[0].offset == 0x00
    assert fields[1].offset == 0x08
    assert fields[2].offset == 0x18

    buf = """
        00 00 00 00 00 00 00 00  08 00 00 00 00 00 00 00
        10 00 00 00 00 00 00 00  18 00 00 00 00 00 00 00
    """
    buf = bytes.fromhex(buf)
    obj = cs.test(buf)

    assert obj.a == 0x00
    assert obj.nested.b == 0x08
    assert obj.nested.c == 0x10
    assert obj.d == 0x18

    assert bytes(obj) == buf


def test_align_bitfield(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint16  a:4;    // 0x00
        uint16  b:4;
        uint64  c:4;    // 0x08
        uint64  d:4;
        uint16  e;      // 0x10
        uint32  f:4;    // 0x14
        uint64  g;      // 0x18
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)

    fields = cs.test.__fields__
    assert fields[0].offset == 0x00
    assert fields[1].offset is None
    assert fields[2].offset == 0x08
    assert fields[3].offset is None
    assert fields[4].offset == 0x10
    assert fields[5].offset == 0x14
    assert fields[6].offset == 0x18

    buf = """
        12 00 00 00 00 00 00 00  12 00 00 00 00 00 00 00
        10 00 00 00 02 00 00 00  18 00 00 00 00 00 00 00
    """
    buf = bytes.fromhex(buf)
    obj = cs.test(buf)

    assert obj.a == 0b10
    assert obj.b == 0b01
    assert obj.c == 0b10
    assert obj.d == 0b01
    assert obj.e == 0x10
    assert obj.f == 0b10
    assert obj.g == 0x18

    assert bytes(obj) == buf


def test_align_bitfield_odd_size(cs: cstruct, compiled: bool) -> None:
    """Test that bit fields that share a value of a type with an odd size are only aligned once, also after a dynamic
    field.
    """
    cdef = """
    struct test {
        uint8   n;
        uint8   a[n];
        uint24  b : 4;
        uint24  c : 4;
        uint8   d;
    };

    struct static {
        uint24  a : 4;
        uint24  b : 4;
        uint8   c;
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)
    assert verify_compiled(cs.static, compiled)

    assert len(cs.static) == 4
    assert [field.offset for field in cs.static.__fields__] == [0, None, 3]
    assert bytes(cs.static(a=1, b=2, c=3)) == b"\x21\x00\x00\x03"

    buf = b"\x01\x01\x00\x00\x21\x00\x00\x03"
    obj = cs.test(buf)

    assert obj.a == [1]
    assert obj.b == 1
    assert obj.c == 2
    assert obj.d == 3
    assert bytes(obj) == buf


def test_align_pointer(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint32  a;
        uint32  *b;
        uint16  c;
        uint16  d;
    };
    """
    cs.pointer = cs.uint64
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)

    fields = cs.test.__fields__
    assert cs.test.__align__
    assert cs.test.__alignment__ == 8
    assert len(cs.test) == 24
    assert fields[0].offset == 0x00
    assert fields[1].offset == 0x08
    assert fields[2].offset == 0x10
    assert fields[3].offset == 0x12

    buf = """
        00 00 00 00 00 00 00 00  18 00 00 00 00 00 00 00
        10 00 12 00 00 00 00 00  18 00 00 00
    """
    buf = bytes.fromhex(buf)
    obj = cs.test(buf)

    assert obj.a == 0x00
    assert obj.b.dereference() == 0x18
    assert obj.c == 0x10
    assert obj.d == 0x12

    assert bytes(obj) == buf[:-4]  # Without pointer value


def test_align_field_after_nested_struct(cs: cstruct, compiled: bool) -> None:
    """Test that the fields after a nested structure are read at their aligned offsets."""
    cdef = """
    struct inner {
        uint16  a;
        uint16  b;
    };

    struct test {
        uint8   a;  // 0x00
        inner   i;  // 0x02
        uint32  c;  // 0x08
        uint8   d;  // 0x0c
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)

    fields = cs.test.__fields__
    assert len(cs.test) == 16
    assert fields[0].offset == 0x00
    assert fields[1].offset == 0x02
    assert fields[2].offset == 0x08
    assert fields[3].offset == 0x0C

    buf = """
        00 00 02 00 04 00 00 00  08 00 00 00 0c 00 00 00
    """
    buf = bytes.fromhex(buf)
    obj = cs.test(buf)

    assert obj.a == 0x00
    assert obj.i.a == 0x02
    assert obj.i.b == 0x04
    assert obj.c == 0x08
    assert obj.d == 0x0C

    assert bytes(obj) == buf


def test_align_after_dynamic_field(cs: cstruct, compiled: bool) -> None:
    """Test that fields after a dynamic field are aligned to the position in the stream."""
    cdef = """
    struct test {
        uint8  n;
        uint8  a[n];
        uint8  b;
        uint32 c;
        uint8  d;
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)

    # Fields after a dynamic field are aligned to the position in the stream, not relative to their preceding field
    buf = b"\x01\xaa\xbb\x00\x01\x02\x03\x04\xcc\x00\x00\x00"
    obj = cs.test(buf)
    assert obj.b == 0xBB
    assert obj.c == 0x04030201
    assert obj.d == 0xCC
    assert bytes(obj) == buf


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("struct packed", "__attribute__((packed))"),
        ("struct __attribute__((packed)) packed", ""),
        ("typedef struct __attribute__((packed))", "packed"),
    ],
)
def test_align_packed(cs: cstruct, compiled: bool, before: str, after: str) -> None:
    """Test that a packed structure isn't aligned, and can start at any offset in an aligned structure, like in C."""
    cs.load(f"{before} {{ uint8 a; uint32 b; uint64 c; }} {after};", compiled=compiled, align=True)

    cdef = """

    struct test {
        uint8   a;
        packed  b;
        uint32  c;
        union {
            uint8   a[5];
            uint32  b;
        } __attribute__((unused, __packed__)) d[2];
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.packed, compiled)
    assert verify_compiled(cs.test, compiled)

    for packed in (cs.packed, cs.copy().packed):
        assert [field.offset for field in packed.__fields__] == [0, 1, 5]
        assert packed.__size__ == 13
        assert packed.__alignment__ == 1

    assert [field.offset for field in cs.test.__fields__] == [0, 1, 16, 20]
    assert cs.test.__size__ == 32
    assert cs.test.__alignment__ == 4

    buf = bytes(range(1, 33))
    obj = cs.test(buf)
    assert obj.b.b == 0x06050403
    assert obj.c == 0x14131211
    assert obj.d[1].b == 0x1D1C1B1A
    # The 2 bytes of padding before c and at the end are written as null bytes
    assert bytes(obj) == buf[:14] + bytes(2) + buf[16:30] + bytes(2)


@pytest.mark.parametrize(
    ("before", "after", "size", "alignment"),
    [
        ("struct __attribute__((aligned(16)))", "", 16, 16),
        ("struct", "__attribute__((__aligned__(4 * 4), unused))", 16, 16),
        # The largest alignment of the platform
        ("struct", "__attribute__((aligned))", 16, 16),
        # Not smaller than the alignment of the fields, unless the structure is packed
        ("struct", "__attribute__((aligned(2)))", 8, 4),
        ("struct", "__attribute__((packed, aligned(2)))", 6, 2),
        # The last one counts
        ("struct __attribute__((aligned(16)))", "__attribute__((aligned(8)))", 8, 8),
        ("union", "__attribute__((aligned(16)))", 16, 16),
    ],
)
def test_align_aligned(cs: cstruct, compiled: bool, before: str, after: str, size: int, alignment: int) -> None:
    """Test that the alignment of a structure can be increased with an attribute, like in C."""
    cdef = f"""
    typedef {before} {{ uint8 a; uint32 b; }} {after} aligned;
    struct test {{ uint8 a; aligned b; uint8 c; }};
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)

    for instance in (cs, cs.copy()):
        assert instance.aligned.__size__ == size
        assert instance.aligned.__alignment__ == alignment
        assert [field.offset for field in instance.test.__fields__] == [0, alignment, alignment + size]

    buf = bytes(range(1, cs.test.__size__ + 1))
    obj = cs.test(buf)
    assert obj.b == cs.aligned(buf[alignment:])
    assert obj.c == alignment + size + 1

    # Nothing is aligned by default
    cs = cs.__class__().load(cdef)
    assert cs.aligned.__size__ == (4 if before == "union" else 5)


@pytest.mark.parametrize(
    ("cdef", "message"),
    [
        ("struct test { uint8 a; } __attribute__((aligned(3)));", "alignment 3 is not a power of two"),
        ("struct test { uint8 a; } __attribute__((aligned(0)));", "alignment 0 is not a power of two"),
        ("struct test { uint8 a; } __attribute__((aligned(N)));", "Unknown identifier: 'N'"),
        ("typedef struct { uint8 a; } test __attribute__((aligned(4)));", "the name of a typedef cannot be aligned"),
    ],
)
def test_align_aligned_invalid(cs: cstruct, cdef: str, message: str) -> None:
    """Test that an invalid alignment is an error, but only if structures are aligned."""
    with pytest.raises(ParserError) as exc_info:
        cs.load(cdef, align=True)
    assert str(exc_info.value).split("\n")[0] == f"line 1: {message}"

    assert cs.load(cdef).test.__size__ == 1


def test_align_field_attributes(cs: cstruct, compiled: bool) -> None:
    """Test that a field or typedef can have attributes, but none that give it another alignment than its type."""
    cdef = """
    typedef uint64 __attribute__((aligned(8))) aligned_u64;

    struct test {
        uint8           a __attribute__((packed)), b __attribute__((unused));
        uint64          c __attribute__((aligned(8)));
        unsigned int __attribute__((aligned(4))) d[2] __attribute__((deprecated("use e")));
        aligned_u64     e;
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)
    assert [field.offset for field in cs.test.__fields__] == [0, 1, 8, 16, 24]
    assert cs.test.__size__ == 32

    for declaration, message in [
        ("struct invalid { uint32 a, b __attribute__((aligned(8))); };", "changing the alignment of field 'b' is "),
        ("struct invalid { uint32 a __attribute__((packed)); };", "changing the alignment of field 'a' is unsupported"),
        ("typedef uint32 __attribute__((aligned(8))) invalid;", "the name of a typedef cannot be aligned"),
    ]:
        with pytest.raises(ParserError, match=f"^line 1: {message}"):
            cs.load(declaration, align=True)

        # Nothing is aligned by default, so it has no effect
        cs.__class__().load(declaration)


def test_align_stream_position(cs: cstruct, compiled: bool) -> None:
    """Test that padding after a dynamic field or at the end of a structure follows the position in the stream."""
    cdef = """
    struct test_static {
        uint8   a;
        uint32  b;
        uint8   c;
    };

    struct test_dynamic {
        uint8   n;
        uint8   a[n];
        uint32  b;
        uint8   c;
    };

    struct nested {
        uint8   a;
        uint32  b;
    };

    struct test_nested {
        uint8   c;
        nested  d;
        uint64  e;
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test_static, compiled)
    assert verify_compiled(cs.test_dynamic, compiled)
    assert verify_compiled(cs.test_nested, compiled)

    # The padding between static fields depends on the structure, the padding at the end on the stream
    fh = BytesIO(b"\xff")
    fh.seek(1)
    assert cs.test_static.write(fh, cs.test_static(a=1, b=2, c=3)) == 11
    assert fh.getvalue() == b"\xff\x01\x00\x00\x00\x02\x00\x00\x00\x03\x00\x00"

    # The padding after a dynamic field depends on the stream
    fh = BytesIO(b"\xff")
    fh.seek(1)
    assert cs.test_dynamic.write(fh, cs.test_dynamic(n=1, a=[2], b=3, c=4)) == 11
    assert fh.getvalue() == b"\xff\x01\x02\x00\x03\x00\x00\x00\x04\x00\x00\x00"

    # The padding at the end of a nested structure depends on the stream too
    fh = BytesIO(b"\xff")
    fh.seek(1)
    assert cs.test_nested.write(fh, cs.test_nested(c=1, d=cs.nested(a=2, b=3), e=4)) == 31
    assert fh.getvalue() == (b"\xff\x01\x00\x00\x00\x02\x00\x00\x00\x03\x00\x00\x00\x00\x00\x00\x00\x04" + bytes(14))
