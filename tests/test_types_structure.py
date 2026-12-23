from __future__ import annotations

import inspect
import json
import re
import sys
from io import BytesIO
from textwrap import dedent
from types import MethodType
from typing import TYPE_CHECKING, Any, BinaryIO
from unittest.mock import patch

import pytest

from dissect.cstruct.cstruct import cstruct
from dissect.cstruct.dump import dumps
from dissect.cstruct.exception import DefinitionError, ResolveError, WriteError
from dissect.cstruct.types import structure
from dissect.cstruct.types.base import Array, BaseType
from dissect.cstruct.types.pointer import Pointer
from dissect.cstruct.types.structure import (
    Field,
    JSONEncoder,
    Structure,
    StructureMetaType,
    UnionProxy,
    asdict,
    asjson,
)
from tests.util import verify_compiled

if TYPE_CHECKING:
    from dissect.cstruct.cstruct import Endianness


@pytest.fixture
def TestStruct(cs: cstruct) -> type[Structure]:
    return cs._make_struct(
        "TestStruct",
        [Field("a", cs.uint32), Field("b", cs.uint32)],
    )


def test_structure(TestStruct: type[Structure]) -> None:
    assert issubclass(TestStruct, Structure)
    assert len(TestStruct.__members__) == 2
    assert TestStruct.__members__["a"].name == "a"
    assert TestStruct.__members__["b"].name == "b"
    assert repr(TestStruct.__members__["a"]) == "<Field a uint32>"

    assert TestStruct.__size__ == 8
    assert TestStruct.__alignment__ == 4

    spec = inspect.getfullargspec(TestStruct.__init__)
    assert spec.args == ["self", "a", "b"]
    assert spec.defaults == (None, None)

    obj = TestStruct(1, 2)
    assert isinstance(obj, TestStruct)
    assert obj.a == 1
    assert obj.b == 2
    assert len(obj) == 8

    obj = TestStruct(a=1)
    assert obj.a == 1
    assert obj.b == 0
    assert len(obj) == 8

    # Test hashing of values
    assert hash((obj.a, obj.b)) == hash(obj)


def test_structure_read(TestStruct: type[Structure]) -> None:
    obj = TestStruct(b"\x01\x00\x00\x00\x02\x00\x00\x00")

    assert isinstance(obj, TestStruct)
    assert obj.a == 1
    assert obj.b == 2


def test_structure_write(TestStruct: type[Structure]) -> None:
    buf = b"\x01\x00\x00\x00\x02\x00\x00\x00"
    obj = TestStruct(buf)

    assert bytes(obj) == buf

    obj = TestStruct(a=1, b=2)
    assert bytes(obj) == buf
    assert bytes(obj) == buf

    obj = TestStruct(a=1)
    assert bytes(obj) == b"\x01\x00\x00\x00\x00\x00\x00\x00"

    obj = TestStruct()
    assert obj.a == 0
    assert bytes(obj) == b"\x00\x00\x00\x00\x00\x00\x00\x00"

    obj.a = None
    assert bytes(obj) == b"\x00\x00\x00\x00\x00\x00\x00\x00"


def test_structure_array_read(TestStruct: type[Structure]) -> None:
    TestStructArray = TestStruct[2]

    assert issubclass(TestStructArray, Array)
    assert TestStructArray.__num_entries__ == 2
    assert TestStructArray.__type__ == TestStruct

    buf = b"\x01\x00\x00\x00\x02\x00\x00\x00\x03\x00\x00\x00\x04\x00\x00\x00"
    obj = TestStructArray(buf)

    assert isinstance(obj, TestStructArray)
    assert len(obj) == 2
    assert obj[0].a == 1
    assert obj[0].b == 2
    assert obj[1].a == 3
    assert obj[1].b == 4

    assert dumps(obj) == buf
    assert obj == [TestStruct(1, 2), TestStruct(3, 4)]

    obj = TestStruct[None](b"\x01\x00\x00\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00")
    assert obj == [TestStruct(1, 2)]


def test_structure_array_write(TestStruct: type[Structure]) -> None:
    TestStructArray = TestStruct[2]

    obj = TestStructArray([TestStruct(1, 2), TestStruct(3, 4)])

    assert len(obj) == 2
    assert dumps(obj) == b"\x01\x00\x00\x00\x02\x00\x00\x00\x03\x00\x00\x00\x04\x00\x00\x00"

    obj = TestStruct[None]([TestStruct(1, 2)])
    assert TestStruct[None].dumps(obj) == b"\x01\x00\x00\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"


def test_structure_array_null_terminated(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct key {
        uint8   id;
        uint32  magic;
    };

    struct bag {
        key     keys[];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.bag, compiled)

    # An empty array is only the terminator, an empty key of 5 null bytes
    assert cs.bag.dumps(cs.bag(keys=[])) == b"\x00" * 5

    keys = [cs.key(id=1, magic=0x11), cs.key(id=2, magic=0x22)]
    data = b"\x01\x11\x00\x00\x00" + b"\x02\x22\x00\x00\x00"

    obj = cs.bag(keys=keys)
    assert cs.bag.dumps(obj) == data + b"\x00" * 5

    obj = cs.bag(data + b"\x00" * 5)
    assert obj.keys == keys

    # Reading stops at the first empty key
    assert cs.bag(data[:5] + b"\x00" * 5 + data[5:]).keys == keys[:1]


def test_structure_modify(cs: cstruct) -> None:
    TestStruct = cs._make_struct("Test", [Field("a", cs.char)])

    assert len(TestStruct.__members__) == len(TestStruct.__lookup__) == 1
    assert len(TestStruct) == 1
    spec = inspect.getfullargspec(TestStruct.__init__)
    assert spec.args == ["self", "a"]
    assert spec.defaults == (None,)

    TestStruct.add_field("b", cs.char)

    assert len(TestStruct.__members__) == len(TestStruct.__lookup__) == 2
    assert len(TestStruct) == 2
    spec = inspect.getfullargspec(TestStruct.__init__)
    assert spec.args == ["self", "a", "b"]
    assert spec.defaults == (None, None)

    with TestStruct.start_update():
        TestStruct.add_field("c", cs.char)
        TestStruct.add_field("d", cs.char)

    assert len(TestStruct.__members__) == len(TestStruct.__lookup__) == 4
    assert len(TestStruct) == 4
    spec = inspect.getfullargspec(TestStruct.__init__)
    assert spec.args == ["self", "a", "b", "c", "d"]
    assert spec.defaults == (None, None, None, None)

    obj = TestStruct(b"abcd")
    assert obj.a == b"a"
    assert obj.b == b"b"
    assert obj.c == b"c"
    assert obj.d == b"d"


def test_structure_single_byte_field(cs: cstruct) -> None:
    TestStruct = cs._make_struct("TestStruct", [Field("a", cs.char)])

    obj = TestStruct(b"aaaa")
    assert obj.a == b"a"

    obj = TestStruct(b"a")
    assert obj.a == b"a"


def test_structure_same_name_method(cs: cstruct) -> None:
    TestStruct = cs._make_struct("TestStruct", [Field("add_field", cs.char)])

    assert isinstance(TestStruct.add_field, MethodType)

    obj = TestStruct(b"a")
    assert obj.add_field == b"a"


def test_structure_bool(TestStruct: type[Structure]) -> None:
    assert bool(TestStruct(1, 2)) is True
    assert bool(TestStruct()) is False
    assert bool(TestStruct(0, 0)) is False


def test_structure_cmp(TestStruct: type[Structure]) -> None:
    assert TestStruct(1, 2) == TestStruct(1, 2)
    assert TestStruct(1, 2) != TestStruct(2, 3)


def test_structure_repr(TestStruct: type[Structure]) -> None:
    obj = TestStruct(1, 2)
    assert repr(obj) == f"<{TestStruct.__name__} a=0x1 b=0x2>"


def test_structure_eof(TestStruct: type[Structure]) -> None:
    with pytest.raises(EOFError):
        TestStruct(b"")

    with pytest.raises(EOFError):
        TestStruct[2](b"\x01\x00\x00\x00\x02\x00\x00\x00")

    with pytest.raises(EOFError):
        TestStruct[None](b"\x01\x00\x00\x00\x02\x00\x00\x00")


def test_structure_definitions(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct _test {
        uint32  a;
        // uint32 comment
        uint32  b;
    } test, test1;
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs._test, compiled)
    assert cs._test.__name__ == "_test"

    # test and test1 are variable names, not type names, so they should not be registered in the cstruct
    with pytest.raises(ResolveError, match="Unknown type test"):
        assert cs.resolve("test")

    with pytest.raises(ResolveError, match="Unknown type test1"):
        assert cs.resolve("test1")

    assert "a" in cs._test.__members__
    assert "b" in cs._test.__members__

    # This will work but is kind of pointless
    cdef = """
    struct {
        uint32  a;
    };
    """
    cs.load(cdef)


def test_structure_definition_simple(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        char    magic[4];
        wchar   wmagic[4];
        uint8   a;
        uint16  b;
        uint32  c;
        char    string[];
        wchar   wstring[];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"testt\x00e\x00s\x00t\x00\x01\x02\x03\x04\x05\x06\x07lalala\x00t\x00e\x00s\x00t\x00\x00\x00"
    obj = cs.test(buf)

    assert obj.magic == b"test"
    assert obj["magic"] == obj.magic
    assert obj.wmagic == "test"
    assert obj.a == 0x01
    assert obj.b == 0x0302
    assert obj.c == 0x07060504
    assert obj.string == b"lalala"
    assert obj.wstring == "test"

    with pytest.raises(AttributeError):
        obj.nope  # noqa: B018

    assert obj.__dynamic_sizes__ == {"string": 7, "wstring": 10}
    assert obj.__sizes__ == {"magic": 4, "wmagic": 8, "a": 1, "b": 2, "c": 4, "string": 7, "wstring": 10}
    assert len(obj) == len(buf)
    assert bytes(obj) == buf

    assert repr(obj)

    fh = BytesIO()
    cs.test.write(fh, obj)
    assert fh.getvalue() == buf


def test_structure_values_dict(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        char    magic[4];
        wchar   wmagic[4];
        uint8   a;
        uint16  b;
        uint32  c;
        char    string[];
        wchar   wstring[];
    };
    """
    cs.load(cdef, compiled=compiled)
    buf = b"testt\x00e\x00s\x00t\x00\x01\x02\x03\x04\x05\x06\x07lalala\x00t\x00e\x00s\x00t\x00\x00\x00"
    obj = cs.test(buf)

    # Test reading all values
    values = obj.__values__
    assert values["magic"] == b"test"
    assert values["wmagic"] == "test"
    assert values["a"] == 0x01
    assert values["b"] == 0x0302
    assert values["c"] == 0x07060504
    assert values["string"] == b"lalala"
    assert values["wstring"] == "test"

    # Test writing a single field through the proxy
    values["a"] = 0xFF
    assert obj.a == 0xFF

    # Test dictionary methods
    assert values.keys() == {"magic", "wmagic", "a", "b", "c", "string", "wstring"}


def test_structure_asdict(cs: cstruct, compiled: bool) -> None:
    """Test that asdict converts nested structures and arrays, and returns other values as they are."""
    cdef = """
    enum Color : uint8 {
        RED = 1
    };

    struct inner {
        uint8   x;
    };

    struct test {
        uint32  a;
        Color   color;
        char    magic[4];
        wchar   wmagic[2];
        inner   nested;
        inner   arr[2];
        uint8   matrix[2][2];
        char    names[2][2];
        struct {
            uint8   anon;
        };
        uint8   class;
        uint8   _;
        uint8   _;
        uint8   bits : 4;
        Color   color_bits : 4;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"\x01\x00\x00\x00\x01testh\x00i\x00\x07\x08\x09\x01\x02\x03\x04abcd\x05\x06\xaa\xbb\x12"
    obj = cs.test(buf)

    result = asdict(obj)
    assert result == {
        "a": 1,
        "color": cs.Color.RED,
        "magic": b"test",
        "wmagic": "hi",
        "nested": {"x": 7},
        "arr": [{"x": 8}, {"x": 9}],
        "matrix": [[1, 2], [3, 4]],
        "names": [b"ab", b"cd"],
        "anon": 5,
        "class": 6,
        "_": 0xBB,
        "bits": 2,
        "color_bits": cs.Color.RED,
    }
    assert list(result) == list(cs.test.__members__)
    assert result["color"] is cs.Color.RED

    # The dicts and lists are new
    result["arr"][0]["x"] = 0
    result["matrix"][0][0] = 0
    assert obj.arr[0].x == 8
    assert obj.matrix[0][0] == 1


def test_structure_asdict_pointer(cs: cstruct, compiled: bool) -> None:
    """Test that asdict doesn't dereference pointers, which may be null."""
    cdef = """
    struct node {
        uint32  value;
        struct node *next;
    };
    """
    cs.pointer = cs.uint32
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.node, compiled)

    obj = cs.node(b"\x01\x00\x00\x00\x08\x00\x00\x00\x02\x00\x00\x00\x00\x00\x00\x00")

    result = asdict(obj)
    assert result == {"value": 1, "next": 8}
    assert result["next"] is obj.next

    assert asdict(obj.next.dereference()) == {"value": 2, "next": 0}


def test_structure_asdict_invalid(cs: cstruct) -> None:
    """Test that asdict and asjson only accept structure instances."""
    cs.load("struct test { uint8 a; };")

    with pytest.raises(TypeError, match=r"^asdict\(\) should be called on Structure instances$"):
        asdict(cs.test)

    with pytest.raises(TypeError, match=r"^asdict\(\) should be called on Structure instances$"):
        asjson(1)


def test_structure_asjson(cs: cstruct, compiled: bool) -> None:
    """Test that bytes are encoded as base64, void as null, and enums, flags and pointers as integers."""
    cdef = """
    enum Color : uint8 {
        RED = 1
    };

    flag Perm : uint8 {
        R = 1,
        W = 2
    };

    struct inner {
        uint8   x;
    };

    struct test {
        Color   color;
        Perm    perm;
        char    magic[4];
        wchar   wmagic[2];
        float   f;
        void    nothing;
        inner   nested;
        char    *name;
    };
    """
    cs.pointer = cs.uint32
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test(b"\x01\x03\x00\xffabh\x00i\x00\x00\x00\xc0\x3f\x07\x10\x00\x00\x00")

    expected = (
        '{"color": 1, "perm": 3, "magic": "AP9hYg==", "wmagic": "hi", "f": 1.5, "nothing": null, '
        '"nested": {"x": 7}, "name": 16}'
    )
    assert asjson(obj) == expected
    assert json.dumps({"header": obj, "nested": [obj.nested]}, cls=JSONEncoder) == (
        f'{{"header": {expected}, "nested": [{{"x": 7}}]}}'
    )

    assert asjson(obj.nested, indent=1) == '{\n "x": 7\n}'
    assert json.dumps(bytearray(b"\x00\xff"), cls=JSONEncoder) == '"AP8="'


def test_structure_definition_simple_be(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        char    magic[4];
        wchar   wmagic[4];
        uint8   a;
        uint16  b;
        uint32  c;
        char    string[];
        wchar   wstring[];
    };
    """
    cs.endian = ">"
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"test\x00t\x00e\x00s\x00t\x01\x02\x03\x04\x05\x06\x07lalala\x00\x00t\x00e\x00s\x00t\x00\x00"
    obj = cs.test(buf)

    assert obj.magic == b"test"
    assert obj.wmagic == "test"
    assert obj.a == 0x01
    assert obj.b == 0x0203
    assert obj.c == 0x04050607
    assert obj.string == b"lalala"
    assert obj.wstring == "test"
    assert bytes(obj) == buf

    for name in obj.__members__:
        assert isinstance(getattr(obj, name), BaseType)


def test_structure_definition_expressions(cs: cstruct, compiled: bool) -> None:
    cdef = """
    #define const 1
    struct test {
        uint8   flag;
        uint8   data_1[(flag & 1) * 4];
        uint8   data_2[flag & (1 << 2)];
        uint8   data_3[const];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test(b"\x01\x00\x01\x02\x03\xff")
    assert obj.flag == 1
    assert obj.data_1 == [0, 1, 2, 3]
    assert obj.data_2 == []
    assert obj.data_3 == [255]

    obj = cs.test(b"\x04\x04\x05\x06\x07\xff")
    assert obj.flag == 4
    assert obj.data_1 == []
    assert obj.data_2 == [4, 5, 6, 7]
    assert obj.data_3 == [255]


@pytest.mark.parametrize(
    "definition",
    [
        "#define count 3",
        "enum { count = 3 };",
        "typedef uint8 count;",
        "struct count { uint8 a; };",
    ],
)
def test_structure_definition_field_precedence(cs: cstruct, compiled: bool, definition: str) -> None:
    """Test that an array size uses the field before it, and not a constant or type with the same name."""
    cdef = """
    struct test {
        uint8   count;
        uint8   n;
        char    a[count];
        char    b[count * n];
    };
    """
    cs.load(definition)
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test(b"\x01\x02abc")
    assert obj.a == b"a"
    assert obj.b == b"bc"


def test_structure_definition_constant_before_field(cs: cstruct, compiled: bool) -> None:
    """Test that an array size uses a constant if the field with the same name comes after the array."""
    cdef = """
    #define count 3
    struct test {
        char    a[count];
        uint8   count;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test(b"abc\x01")
    assert obj.a == b"abc"
    assert obj.count == 1


def test_structure_definition_sizes(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct static {
        uint32  test;
    };

    struct dynamic {
        uint32  test[];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.static, compiled)
    assert verify_compiled(cs.dynamic, compiled)

    assert len(cs.static) == 4

    cs.static.add_field("another", cs.uint32)
    assert len(cs.static) == 8
    cs.static.add_field("atoffset", cs.uint32, offset=12)
    assert len(cs.static) == 16

    obj = cs.static(b"\x01\x00\x00\x00\x02\x00\x00\x00\x00\x00\x00\x00\x03\x00\x00\x00")
    assert obj.test == 1
    assert obj.another == 2
    assert obj.atoffset == 3

    with pytest.raises(TypeError, match="Dynamic size"):
        len(cs.dynamic)


def test_structure_definition_nested(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test_named {
        char magic[4];
        struct {
            uint32 a;
            uint32 b;
        } a;
        struct {
            char   c[8];
        } b;
    };

    struct test_anonymous {
        char magic[4];
        struct {
            uint32 a;
            uint32 b;
        };
        struct {
            char   c[8];
        };
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test_named, compiled)
    assert verify_compiled(cs.test_anonymous, compiled)

    assert len(cs.test_named) == len(cs.test_anonymous) == 20

    data = b"zomg\x39\x05\x00\x00\x28\x23\x00\x00deadbeef"
    obj = cs.test_named(data)
    assert obj.magic == b"zomg"
    assert obj.a.a == 1337
    assert obj.a.b == 9000
    assert obj.b.c == b"deadbeef"
    assert bytes(obj) == data

    obj = cs.test_anonymous(data)
    assert obj.magic == b"zomg"
    assert obj.a == 1337
    assert obj.b == 9000
    assert obj.c == b"deadbeef"
    assert bytes(obj) == data


def test_structure_definition_write(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        char    magic[4];
        wchar   wmagic[4];
        uint8   a;
        uint16  b;
        uint32  c;
        char    string[];
        wchar   wstring[];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"testt\x00e\x00s\x00t\x00\x01\x02\x03\x04\x05\x06\x07lalala\x00t\x00e\x00s\x00t\x00\x00\x00"

    obj = cs.test()
    obj.magic = b"test"
    obj.wmagic = "test"
    obj.a = 0x01
    obj.b = 0x0302
    obj.c = 0x07060504
    obj.string = b"lalala"
    obj.wstring = "test"

    with pytest.raises(AttributeError):
        obj.nope  # noqa: B018

    assert bytes(obj) == buf

    inst = cs.test(
        magic=b"test",
        wmagic="test",
        a=0x01,
        b=0x0302,
        c=0x07060504,
        string=b"lalala",
        wstring="test",
    )
    assert bytes(inst) == buf


def test_structure_definition_write_be(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        char    magic[4];
        wchar   wmagic[4];
        uint8   a;
        uint16  b;
        uint32  c;
        char    string[];
        wchar   wstring[];
    };
    """
    cs.endian = ">"
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"test\x00t\x00e\x00s\x00t\x01\x02\x03\x04\x05\x06\x07lalala\x00\x00t\x00e\x00s\x00t\x00\x00"

    obj = cs.test()
    obj.magic = b"test"
    obj.wmagic = "test"
    obj.a = 0x01
    obj.b = 0x0203
    obj.c = 0x04050607
    obj.string = b"lalala"
    obj.wstring = "test"

    assert bytes(obj) == buf


def test_structure_definition_write_anonymous(cs: cstruct) -> None:
    cdef = """
    struct test {
        uint32 a;
        union {
            struct {
                uint16 b1;
                uint16 b2;
            };
            uint32 b;
        };
        uint32 c;
    };
    """
    cs.load(cdef)

    obj = cs.test(a=1, c=3)
    assert bytes(obj) == b"\x01\x00\x00\x00\x00\x00\x00\x00\x03\x00\x00\x00"


def test_structure_field_discard(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint8 a;
        uint8 _;
        uint16 b;
        uint16 _;
        uint16 c;
        char d;
        char _;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    # The discarded fields are read too, so that the fields after them are read from the right offset
    fh = BytesIO(b"\x01\x02\x03\x00\x04\x00\x05\x00abrest")
    obj = cs.test(fh)
    assert (obj.a, obj.b, obj.c, obj.d) == (1, 3, 5, b"a")
    assert fh.tell() == 10


def test_structure_field_discard_write(cs: cstruct, compiled: bool) -> None:
    """Test that discarded fields of all kinds are written as null bytes, and the last one with its value."""
    cdef = """
    enum Color : uint8 { RED = 1 };
    struct inner { uint8 x; uint8 y; };
    struct dynamic { uint8 n; char data[n]; };

    struct test {
        uint8   _;
        uint8   a;
        uint16  _ : 4;
        uint16  b : 12;
        char    _[2];
        wchar   _;
        Color   _;
        inner   _;
        inner   _[2];
        uint24  _;
        dynamic c;
        inner   _[1][1];
        uint32  _;
        uint8   d;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test(b"\xff\x01\x2f\x00" + b"\xff" * 14 + b"\x01a" + b"\xff" * 2 + b"\x02\x03\x04\x05\x06")
    assert (obj.a, obj.b, obj.c.data, obj._, obj.d) == (1, 2, b"a", 0x05040302, 6)
    assert bytes(obj) == b"\x00\x01\x20" + b"\x00" * 15 + b"\x01a" + b"\x00" * 2 + b"\x02\x03\x04\x05\x06"


def test_structure_field_duplicate(cs: cstruct) -> None:
    cdef = """
    struct test {
        uint8 a;
        uint8 a;
    };
    """
    with pytest.raises(DefinitionError, match=r"(?m)^line 2: Duplicate field name: a$") as exc_info:
        cs.load(cdef)

    # The error of the structure, with the traceback of where it was raised
    assert str(exc_info.value.__cause__) == "Duplicate field name: a"


def test_structure_definition_self(cs: cstruct) -> None:
    cdef = """
    struct test {
        uint32 a;
        struct test * b;
    };
    """
    cs.load(cdef)

    assert issubclass(cs.test.__members__["b"].type, Pointer)
    assert cs.test.__members__["b"].type.__type__ is cs.test


def test_align_struct_in_struct(cs: cstruct) -> None:
    with patch.object(StructureMetaType, "_update_fields") as update_fields:
        cs._make_struct("test", [Field("a", cs.uint64)], align=True)

        _, kwargs = update_fields.call_args
        assert kwargs["align"]


def test_structure_default(cs: cstruct, compiled: bool) -> None:
    cdef = """
    enum Enum {
        a = 0,
        b = 1
    };

    flag Flag {
        a = 0,
        b = 1
    };

    struct test {
        uint32  t_int;
        uint32  t_int_array[2];
        uint24  t_bytesint;
        uint24  t_bytesint_array[2];
        char    t_char;
        char    t_char_array[2];
        wchar   t_wchar;
        wchar   t_wchar_array[2];
        Enum    t_enum;
        Enum    t_enum_array[2];
        Flag    t_flag;
        Flag    t_flag_array[2];
        uint8   *t_pointer;
        uint8   *t_pointer_array[2];
    };

    struct test_nested {
        test    t_struct;
        test    t_struct_array[2];
    };
    """
    cs.pointer = cs.uint8
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    assert cs.test() == cs.test.__default__()

    obj = cs.test.__default__()
    assert obj.t_int == 0
    assert obj.t_int_array == [0, 0]
    assert obj.t_bytesint == 0
    assert obj.t_bytesint_array == [0, 0]
    assert obj.t_char == b"\x00"
    assert obj.t_char_array == b"\x00\x00"
    assert obj.t_wchar == "\x00"
    assert obj.t_wchar_array == "\x00\x00"
    assert obj.t_enum == cs.Enum(0)
    assert obj.t_enum_array == [cs.Enum(0), cs.Enum(0)]
    assert obj.t_flag == cs.Flag(0)
    assert obj.t_flag_array == [cs.Flag(0), cs.Flag(0)]
    assert obj.t_pointer == 0
    assert isinstance(obj.t_pointer, Pointer)
    assert obj.t_pointer_array == [0, 0]
    assert isinstance(obj.t_pointer_array[0], Pointer)
    assert isinstance(obj.t_pointer_array[1], Pointer)

    assert bytes(obj) == b"\x00" * 57

    for name in obj.__members__:
        assert isinstance(getattr(obj, name), BaseType)

    assert cs.test_nested() == cs.test_nested.__default__()

    obj = cs.test_nested.__default__()
    assert obj.t_struct == cs.test.__default__()
    assert obj.t_struct_array == [cs.test.__default__(), cs.test.__default__()]

    assert bytes(obj) == b"\x00" * 171

    for name in obj.__members__:
        assert isinstance(getattr(obj, name), BaseType)


def test_structure_default_dynamic(cs: cstruct, compiled: bool) -> None:
    cdef = """
    enum Enum {
        a = 0,
        b = 1
    };

    flag Flag {
        a = 0,
        b = 1
    };

    struct test {
        uint8   x;
        uint32  t_int_array_n[];
        uint32  t_int_array_d[x];
        uint24  t_bytesint_array_n[];
        uint24  t_bytesint_array_d[x];
        char    t_char_array_n[];
        char    t_char_array_d[x];
        wchar   t_wchar_array_n[];
        wchar   t_wchar_array_d[x];
        Enum    t_enum_array_n[];
        Enum    t_enum_array_d[x];
        Flag    t_flag_array_n[];
        Flag    t_flag_array_d[x];
        uint8   *t_pointer_n[];
        uint8   *t_pointer_d[x];
    };

    struct test_nested {
        uint8   x;
        test    t_struct_n[];
        test    t_struct_array_d[x];
    };
    """
    cs.pointer = cs.uint8
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    assert cs.test() == cs.test.__default__()

    obj = cs.test()
    assert obj.t_int_array_n == obj.t_int_array_d == []
    assert obj.t_bytesint_array_n == obj.t_bytesint_array_d == []
    assert obj.t_char_array_n == obj.t_char_array_d == b""
    assert obj.t_wchar_array_n == obj.t_wchar_array_d == ""
    assert obj.t_enum_array_n == obj.t_enum_array_d == []
    assert obj.t_flag_array_n == obj.t_flag_array_d == []
    assert obj.t_pointer_n == obj.t_pointer_d == []

    assert bytes(obj) == b"\x00" * 20

    for name in obj.__members__:
        assert isinstance(getattr(obj, name), BaseType)

    assert cs.test_nested() == cs.test_nested.__default__()

    obj = cs.test_nested.__default__()
    assert obj.t_struct_n == obj.t_struct_array_d == []

    assert bytes(obj) == b"\x00" * 21

    for name in obj.__members__:
        assert isinstance(getattr(obj, name), BaseType)


def test_structure_partial_initialization(cs: cstruct) -> None:
    cdef = """
    struct test {
        uint8 a;
        uint8 b;
    };
    """
    cs.load(cdef)

    obj = cs.test()
    assert obj.a == 0
    assert obj.b == 0
    assert str(obj) == "<test a=0x0 b=0x0>"
    assert obj.__sizes__ == {"a": 1, "b": 1}

    obj = cs.test(1, 1)
    assert obj.a == 1
    assert obj.b == 1
    assert str(obj) == "<test a=0x1 b=0x1>"
    assert obj.__sizes__ == {"a": 1, "b": 1}

    obj = cs.test(1)
    assert obj.a == 1
    assert obj.b == 0
    assert str(obj) == "<test a=0x1 b=0x0>"
    assert obj.__sizes__ == {"a": 1, "b": 1}

    obj = cs.test(a=1)
    assert obj.a == 1
    assert obj.b == 0
    assert str(obj) == "<test a=0x1 b=0x0>"
    assert obj.__sizes__ == {"a": 1, "b": 1}

    obj = cs.test(b=1)
    assert obj.a == 0
    assert obj.b == 1
    assert str(obj) == "<test a=0x0 b=0x1>"


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("uint16 x", 1, 1),
        ("uint16 x", "1", 1),
        ("uint16 x", b"\x01\x00", 1),
        ("uint24 x", 1.5, 1),
        ("uleb128 x", "1", 1),
        ("double x", 1.5, 1.5),
        ("float x", "1", 1.0),
        ("Color x", 1, 1),
        ("Color x", b"\x01", 1),
        ("uint8 *x", 4, 4),
        ("uint8 *x", "4", 4),
        ("uint16 x : 4", 1, 1),
        ("char x", 0x41, b"A"),
        ("char x[4]", b"ab", b"ab\x00\x00"),
        ("char x[4]", [0x61], b"a\x00\x00\x00"),
        ("char x[4]", BytesIO(b"abcdef"), b"abcd"),
        ("wchar x", "a", "a"),
        ("wchar x", b"a\x00", "a"),
        ("wchar x[4]", "ab", "ab\x00\x00"),
        ("uint16 x[2]", [1], [1, 0]),
        ("uint16 x[2]", (1, 2), [1, 2]),
        ("uint16 x[2]", b"\x01\x00\x02\x00", [1, 2]),
        ("uint16 x[2]", BytesIO(b"\x01\x00\x02\x00"), [1, 2]),
    ],
)
def test_structure_init_convert(cs: cstruct, field: str, value: Any, expected: Any) -> None:
    """Test that values given to a structure are converted like the types of their fields do, e.g. by parsing bytes."""
    cdef = f"""
    enum Color : uint8 {{
        RED = 1
    }};

    struct test {{
        {field};
    }};
    """
    cs.load(cdef)

    obj = cs.test(x=value)
    assert type(obj.x) is cs.test.__members__["x"].type
    assert obj.x == expected
    assert dumps(obj.x) == dumps(obj)


@pytest.mark.parametrize(
    ("field", "value", "exception", "message"),
    [
        ("uint16 x", "a", ValueError, "invalid literal for int() with base 10: 'a'"),
        ("uint16 x", b"\x01", EOFError, "Read 1 bytes, but expected 2"),
        ("uint16 x", b"\x01\x00\x02", ValueError, "Expected 2 bytes for uint16, got 3 instead."),
        ("uint24 x", b"\x00" * 4, ValueError, "Expected 3 bytes for uint24, got 4 instead."),
        ("uleb128 x", b"\x01\x02", ValueError, "Expected 1 bytes for uleb128, got 2 instead."),
        ("char x", "a", TypeError, "Cannot create char from str, encode to bytes first"),
        ("char x[2]", b"abc", ValueError, "Expected static array size 2, got 3 instead."),
        ("wchar x", 1, TypeError, "Cannot create wchar from int"),
        ("wchar x[2]", "abc", ValueError, "Expected static array size 2, got 3 instead."),
        ("uint16 x[2]", [1, 2, 3], ValueError, "Expected static array size 2, got 3 instead."),
        ("uint16 x[2]", 1, TypeError, "Cannot create uint16[2] from int"),
        ("uint16 x[2]", "ab", TypeError, "Cannot create uint16[2] from str"),
        ("uint16 x[2]", b"\x01\x00", EOFError, "Read 2 bytes, but expected 4"),
        ("uint16 x[2]", b"\x01\x00\x02\x00\x03", ValueError, "Expected 4 bytes for uint16[2], got 5 instead."),
        ("dynamic x", b"\x01\xaa\xbb", ValueError, "Expected 2 bytes for dynamic, got 3 instead."),
    ],
)
def test_structure_init_convert_invalid(
    cs: cstruct, field: str, value: Any, exception: type[Exception], message: str
) -> None:
    """Test that values given to a structure that can't be converted to the types of their fields raise an error."""
    cdef = f"""
    enum Color : uint8 {{
        RED = 1
    }};

    struct dynamic {{
        uint8   n;
        uint8   data[n];
    }};

    struct test {{
        {field};
    }};
    """
    cs.load(cdef)

    with pytest.raises(exception, match=f"^{re.escape(message)}$"):
        cs.test(x=value)


def test_structure_init_convert_enum(cs: cstruct) -> None:
    """Test that a member of another enum given to an enum field becomes the member with the same value."""
    cdef = """
    enum Color : uint8 {
        RED = 1
    };

    enum Other : uint8 {
        X = 1
    };

    struct test {
        Color x;
    };
    """
    cs.load(cdef)

    assert cs.test(x=cs.Other.X).x is cs.Color.RED
    assert cs.Color(cs.Other.X) is cs.Color.RED


def test_structure_init_convert_structure(cs: cstruct) -> None:
    """Test that a structure field converts values like its structure type, but keeps values that are structures."""
    cdef = """
    struct inner {
        uint8   a;
        uint8   b;
    };

    struct test {
        inner   x;
    };

    union wrapper {
        inner   x;
        uint16  y;
    };
    """
    cs.load(cdef)

    assert cs.test(x=b"\x01\x02").x == cs.inner(a=1, b=2)
    assert cs.test(x=1).x == cs.inner(a=1)

    with pytest.raises(ValueError, match=r"^Expected 2 bytes for inner, got 3 instead\.$"):
        cs.test(x=b"\x01\x02\x03")

    # E.g. a structure of another cstruct instance, or a structure in a union
    other = cstruct().load(cdef).inner(a=1, b=2)
    assert cs.test(x=other).x is other

    proxy = cs.wrapper(y=0x0201).x
    assert type(proxy) is UnionProxy
    assert cs.test(x=proxy).x is proxy
    assert bytes(cs.test(x=proxy)) == b"\x01\x02"


def test_structure_init_convert_pointer(cs: cstruct) -> None:
    """Test that a pointer given to a field of another pointer type gets that type, and can still be dereferenced."""
    cdef = """
    struct test {
        uint8  *x;
    };

    struct other {
        uint16 *x;
    };
    """
    cs.pointer = cs.uint8
    cs.load(cdef)

    obj = cs.other(x=cs.test(b"\x01\x2a\x01").x)
    assert type(obj.x) is cs.other.__members__["x"].type
    assert obj.x.dereference() == 0x012A


def test_structure_read_no_convert(cs: cstruct) -> None:
    """Test that reading a structure doesn't convert the values that are read, but values given to it are."""
    converted = []

    class Custom(BaseType):
        @classmethod
        def _read(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> int:
            return cls.__cs__.uint8._read(stream, endian=endian)

        @classmethod
        def _write(cls, stream: BinaryIO, data: int, *, endian: Endianness) -> int:
            return cls.__cs__.uint8._write(stream, data, endian=endian)

        @classmethod
        def _normalize(cls, value: int) -> int:
            converted.append(value)
            return value

    cs.add_custom_type("custom", Custom, size=1)
    cdef = """
    struct test {
        custom  a;
        uint8   b;
    };
    """
    cs.load(cdef)

    assert cs.test(b"\x01\x02").a == 1
    assert converted == []

    assert cs.test(a=1, b=2).a == 1
    assert converted == [1]


def test_codegen_make_init() -> None:
    _make__init__ = structure._make_structure__init__.__wrapped__.__wrapped__

    result = _make__init__([f"_{n}" for n in range(5)])
    expected = """
    def __init__(self, /, _0 = None, _1 = None, _2 = None, _3 = None, _4 = None):
     self._0 = _0_default() if _0 is None else _0 if type(_0) is _0_type else _0_normalize(_0)
     self._1 = _1_default() if _1 is None else _1 if type(_1) is _1_type else _1_normalize(_1)
     self._2 = _2_default() if _2 is None else _2 if type(_2) is _2_type else _2_normalize(_2)
     self._3 = _3_default() if _3 is None else _3 if type(_3) is _3_type else _3_normalize(_3)
     self._4 = _4_default() if _4 is None else _4 if type(_4) is _4_type else _4_normalize(_4)
    """
    assert result == dedent(expected[1:].rstrip())

    structure._make_structure__init__.cache_clear()
    assert structure._make_structure__init__.cache_info() == (0, 0, 128, 0)
    result = structure._make_structure__init__(5)
    assert structure._make_structure__init__.cache_info() == (0, 1, 128, 1)
    cached = structure._make_structure__init__(5)
    assert structure._make_structure__init__.cache_info() == (1, 1, 128, 1)
    assert result is cached


def test_codegen_hashable(cs: cstruct) -> None:
    hashable_fields = [Field("a", cs.uint8), Field("b", cs.uint8)]
    unhashable_fields = [Field("a", cs.uint8[2]), Field("b", cs.uint8)]

    with pytest.raises(TypeError, match="unhashable type: 'uint8\\[2\\]'"):
        hash(unhashable_fields[0].type.__default__())

    assert hash(structure._generate_structure__init__(hashable_fields).__code__)
    assert hash(structure._generate_structure__init__(unhashable_fields).__code__)


def test_structure_definition_newline(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        char    magic[4
        ];

        wchar   wmagic[4];
        uint8   a;
        uint16  b;
        uint32  c;
        char    string[];
        wchar   wstring[];
    };
    """
    cs.endian = ">"
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"test\x00t\x00e\x00s\x00t\x01\x02\x03\x04\x05\x06\x07lalala\x00\x00t\x00e\x00s\x00t\x00\x00"

    obj = cs.test()
    obj.magic = b"test"
    obj.wmagic = "test"
    obj.a = 0x01
    obj.b = 0x0203
    obj.c = 0x04050607
    obj.string = b"lalala"
    obj.wstring = "test"

    assert bytes(obj) == buf


def test_cdef_struct(cs: cstruct) -> None:
    cs.load("struct Point { int32 x; int32 y; };")

    assert cs.Point.cdef() == dedent(
        """\
        struct Point {
            int32 x;
            int32 y;
        };"""
    )


def test_cdef_arrays_pointers_bitfields(cs: cstruct) -> None:
    cs.load(
        """
        struct Test {
            char magic[4];
            uint32 dynamic[len];
            uint8 terminated[];
            uint32 *ptr;
            uint16 field : 4;
        };
        """
    )

    assert cs.Test.cdef() == dedent(
        """\
        struct Test {
            char magic[4];
            uint32 dynamic[len];
            uint8 terminated[];
            uint32 *ptr;
            uint16 field : 4;
        };"""
    )


def test_cdef_anonymous_nested(cs: cstruct) -> None:
    cs.load(
        """
        struct Test {
            struct {
                uint8 a;
                uint8 b;
            } named;
            struct {
                uint32 c;
            };
        };
        """
    )

    assert cs.Test.cdef() == dedent(
        """\
        struct Test {
            struct {
                uint8 a;
                uint8 b;
            } named;
            struct {
                uint32 c;
            };
        };"""
    )


def test_cdef_referenced_define(cs: cstruct) -> None:
    cs.load(
        """
        #define HEADER_SIZE 8
        #define UNUSED 99
        struct Test {
            uint32 count;
            uint8 data[count * HEADER_SIZE];
        };
        """
    )

    # Only the constant referenced in the array size should be emitted
    assert cs.Test.cdef(recursive=True) == dedent(
        """\
        #define HEADER_SIZE 8

        struct Test {
            uint32 count;
            uint8 data[count * HEADER_SIZE];
        };"""
    )

    reparsed = cstruct()
    reparsed.load(cs.Test.cdef(recursive=True))
    assert reparsed.consts["HEADER_SIZE"] == 8
    assert "UNUSED" not in reparsed.consts


def test_cdef_referenced_define_deduplicated(cs: cstruct) -> None:
    """Constants referenced from multiple fields or nested structs should be emitted once,
    as a single contiguous block (no blank lines between ``#define`` entries).
    """
    cs.load(
        """
        #define HEADER_SIZE 8
        #define TRAILER_SIZE 4
        struct Inner {
            uint32 n;
            uint8 payload[n * HEADER_SIZE];
        };
        struct Test {
            uint32 count;
            uint8 data[count * HEADER_SIZE];
            uint8 tail[count * TRAILER_SIZE];
            uint8 pad[count * HEADER_SIZE + count];
            Inner inner;
        };
        """
    )

    assert cs.Test.cdef(recursive=True) == dedent(
        """\
        #define HEADER_SIZE 8
        #define TRAILER_SIZE 4

        struct Inner {
            uint32 n;
            uint8 payload[n * HEADER_SIZE];
        };

        struct Test {
            uint32 count;
            uint8 data[count * HEADER_SIZE];
            uint8 tail[count * TRAILER_SIZE];
            uint8 pad[count * HEADER_SIZE + count];
            Inner inner;
        };"""
    )


def test_cdef_non_recursive_references_by_name(cs: cstruct) -> None:
    cs.load("struct Inner { uint32 a; }; struct Outer { Inner inner; };")

    assert cs.Outer.cdef() == dedent(
        """\
        struct Outer {
            Inner inner;
        };"""
    )


def test_cdef_recursive(cs: cstruct) -> None:
    cs.load(
        """
        enum Color : uint16 { RED = 1, GREEN = 2 };
        struct Inner { uint32 a; };
        struct Outer { Inner inner; Color color; };
        """
    )

    assert cs.Outer.cdef(recursive=True) == dedent(
        """\
        struct Inner {
            uint32 a;
        };

        enum Color : uint16 {
            RED = 1,
            GREEN = 2,
        };

        struct Outer {
            Inner inner;
            Color color;
        };"""
    )


def test_cdef_recursive_array_typedef(cs: cstruct) -> None:
    """Test that the typedef of an array that a pointer refers to is part of the result, with its own types."""
    cs.load("struct Inner { uint32 a; }; typedef Inner Pair[2]; struct Outer { Pair *pairs; };")

    assert cs.Outer.cdef(recursive=True) == dedent(
        """\
        struct Inner {
            uint32 a;
        };

        typedef Inner Pair[2];

        struct Outer {
            Pair *pairs;
        };"""
    )


def test_cdef_recursive_self_reference(cs: cstruct) -> None:
    cs.load("struct Node { uint32 value; Node *next; };")

    # Should not recurse infinitely on self-referencing structures
    assert cs.Node.cdef(recursive=True) == dedent(
        """\
        struct Node {
            uint32 value;
            Node *next;
        };"""
    )


def test_cdef_round_trip(cs: cstruct) -> None:
    cs.load(
        """
        enum Color : uint16 { RED = 1, GREEN = 2, BLUE = 4 };
        struct Point { int32 x; int32 y; };
        union Val { uint32 as_int; float as_float; };
        struct Header {
            char magic[4];
            uint32 version;
            Color color;
            Point points[2];
            Val v;
            uint32 *ptr;
            struct { uint8 a : 3; uint8 b : 5; } bits;
        };
        """
    )

    reparsed = cstruct()
    reparsed.load(cs.Header.cdef(recursive=True))

    for name in ("Header", "Point", "Color", "Val"):
        original = getattr(cs, name)
        result = getattr(reparsed, name)
        assert len(original) == len(result)

        if hasattr(original, "__fields__"):
            assert [f._name for f in original.__fields__] == [f._name for f in result.__fields__]
            assert [f.offset for f in original.__fields__] == [f.offset for f in result.__fields__]


def test_structure_changing_endian(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint32 a;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert cs.endian == "<"

    buf = b"\x01\x02\x03\x04"
    obj = cs.test(buf)

    assert obj.a == 0x04030201

    assert bytes(obj) == buf

    obj = cs.test(buf, endian=">")
    assert obj.a == 0x01020304

    assert cs.test.dumps(obj, endian=">") == buf


def test_structure_endian_name_conflict(cs: cstruct, compiled: bool) -> None:
    cdef = """
    struct test {
        uint32 endian;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)
    assert cs.endian == "<"

    assert cs.test(endian=69).endian == 69
    assert cs.test(b"\x45\x00\x00\x00").endian == 69
    assert cs.test(b"\x45\x00\x00\x00", endian=">").endian == 0x45000000

    with pytest.raises(EOFError):
        cs.test(b"", endian=">")


def test_structure_changing_endian_field_types(cs: cstruct, compiled: bool) -> None:
    """Test that the endian argument is used for wchar and non-standard integer fields too."""
    cdef = """
    struct test {
        uint16  a;
        wchar   b[2];
        wchar   c;
        int24   d;
        uint24  e[2];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = bytes(range(1, 18))
    obj = cs.test(buf)

    assert obj.a == 0x0201
    assert obj.b == "\u0403\u0605"
    assert obj.c == "\u0807"
    assert obj.d == 0x0B0A09
    assert obj.e == [0x0E0D0C, 0x11100F]

    assert bytes(obj) == buf

    obj = cs.test(buf, endian=">")

    assert obj.a == 0x0102
    assert obj.b == "\u0304\u0506"
    assert obj.c == "\u0708"
    assert obj.d == 0x090A0B
    assert obj.e == [0x0C0D0E, 0x0F1011]

    assert cs.test.dumps(obj, endian=">") == buf


def test_structure_subclass_init(cs: cstruct, compiled: bool) -> None:
    """Test that subclasses of a structure call their own __init__ method when reading."""
    cdef = """
    struct test {
        uint32  a;
        uint32  b;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    class Subclass(cs.test):
        def __init__(self, a: int | None = None, b: int | None = None):
            super().__init__(a, b)
            self.initialized = True

    obj = Subclass(b"\x01\x00\x00\x00\x02\x00\x00\x00")
    assert isinstance(obj, Subclass)
    assert obj.initialized
    assert (obj.a, obj.b) == (1, 2)

    class PlainSubclass(cs.test):
        pass

    obj = PlainSubclass(b"\x01\x00\x00\x00\x02\x00\x00\x00")
    assert type(obj) is PlainSubclass
    assert (obj.a, obj.b) == (1, 2)

    obj = cs.test(b"\x01\x00\x00\x00\x02\x00\x00\x00")
    assert type(obj) is cs.test
    assert list(obj.__dict__) == ["a", "b", "__dynamic_sizes__"]


def test_structure_default_not_shared(cs: cstruct, compiled: bool) -> None:
    """Test that nested structures and arrays in default values aren't shared between instances or array entries."""
    cdef = """
    struct nested {
        uint8 a;
    };

    struct test {
        nested b;
        uint8  c[2];
        nested d[2];
        uint8  e[2][2];
    };
    """
    cs.load(cdef, compiled=compiled)

    obj = cs.test()
    obj.b.a = 1
    obj.c[0] = 2
    obj.d[0].a = 3
    obj.e[0][0] = 4

    # Entries of an array are separate values
    assert obj.d[1].a == 0
    assert obj.e[1] == [0, 0]

    # Values of different instances are separate values
    assert bytes(cs.test()) == b"\x00\x00\x00\x00\x00\x00\x00\x00\x00"


def test_structure_write_return_value(cs: cstruct, compiled: bool) -> None:
    """Test that writing a structure returns the amount of bytes written, including padding and bit fields."""
    cdef = """
    struct test {
        uint8  a;
        uint16 b : 4;
        uint16 c : 12;
        uint32 d;
        uint8  e;
    };
    """
    cs.load(cdef, compiled=compiled, align=True)

    assert verify_compiled(cs.test, compiled)

    fh = BytesIO()
    assert cs.test.write(fh, cs.test(a=1, b=2, c=3, d=4, e=5)) == 12
    assert fh.getvalue() == b"\x01\x00\x32\x00\x04\x00\x00\x00\x05\x00\x00\x00"


def test_structure_write_missing_attribute(cs: cstruct, compiled: bool) -> None:
    """Test that writing a structure raises an error for missing attributes, instead of writing a default value."""
    cdef = """
    struct nested {
        uint8 a;
    };

    struct test {
        uint8  b;
        nested c;
        uint8  n;
        uint8  d[n];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test(b=1, c=cs.nested(a=2), n=1, d=[3])
    assert bytes(obj) == b"\x01\x02\x01\x03"

    del obj.b
    with pytest.raises(WriteError, match=r"^Cannot write test: 'test' object has no attribute 'b'$"):
        bytes(obj)

    obj = cs.test(b=1, c=cs.nested(a=2), n=1, d=[3])
    del obj.d
    with pytest.raises(WriteError, match=r"^Cannot write test: 'test' object has no attribute 'd'$"):
        bytes(obj)

    obj = cs.test(b=1, c=cs.nested(a=2), n=1, d=[3])
    del obj.c.a
    with pytest.raises(WriteError, match=r"^Cannot write test\.c: 'nested' object has no attribute 'a'$"):
        bytes(obj)


def test_structure_write_dynamic(cs: cstruct, compiled: bool) -> None:
    """Test that dynamic fields are written by the length of their value instead of by evaluating their expression."""
    cdef = """
    struct test {
        uint8   n;
        uint16  a[n];
        uint8   b;
        char    c[n];
        wchar   d[];
        uint8   e;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"\x02\x01\x00\x02\x00\x03ab\x78\x00\x00\x00\x04"
    fh = BytesIO()
    assert cs.test.write(fh, cs.test(buf)) == len(buf)
    assert fh.getvalue() == buf

    # The length of a value doesn't have to match the expression
    assert (
        bytes(cs.test(n=1, a=[1, 2, 3], b=4, c=b"xy", d="", e=5)) == b"\x01\x01\x00\x02\x00\x03\x00\x04xy\x00\x00\x05"
    )


def test_structure_write_nested(cs: cstruct, compiled: bool) -> None:
    """Test that nested structures are written in both endiannesses, and raise errors for invalid values."""
    cdef = """
    struct inner {
        uint8   a;
        char    b[2];
    };

    struct nested {
        uint16  c;
        inner   d;
    };

    struct test {
        uint8   e;
        nested  f;
        uint8   g;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    buf = b"\x01\x02\x00\x03ab\x04"
    obj = cs.test(buf)
    assert bytes(obj) == buf
    assert cs.test.dumps(obj, endian=">") == b"\x01\x00\x02\x03ab\x04"

    # Any other value that isn't a structure doesn't have the attributes to write
    obj = cs.test(e=1, g=4)
    obj.f = 5
    with pytest.raises(WriteError, match=r"^Cannot write test\.f: 'int' object has no attribute "):
        bytes(obj)

    obj.f = cs.nested(c=2)
    obj.f.d = 5
    with pytest.raises(WriteError, match=r"^Cannot write test\.f\.d: 'int' object has no attribute "):
        bytes(obj)

    inner = cs.inner(a=3)
    inner.b = b"abc"
    with pytest.raises(
        WriteError, match=r"^Cannot write test\.f\.d\.b: Expected static array size 2, got 3 instead\.$"
    ):
        bytes(cs.test(e=1, f=cs.nested(c=2, d=inner), g=4))


@pytest.mark.parametrize(
    ("name", "value", "path"),
    [
        ("a", "1", "a"),
        ("c", "1", "c"),
        ("d", "1", "d"),
        ("e", "1", "e"),
        ("g", 256, "g"),
        ("h", [1, 256], r"h\[1\]"),
        ("i", [[1, 2], [3, 256]], r"i\[1\]\[1\]"),
        ("j", lambda cs: [cs.inner(), cs.inner(y=256)], r"j\[1\]\.y"),
    ],
)
def test_structure_write_error_field(cs: cstruct, compiled: bool, name: str, value: Any, path: str) -> None:
    """Test that an error when writing a structure names the field with the invalid value, and the index in arrays."""
    cdef = """
    enum Color : uint8 {
        RED = 1
    };

    struct inner {
        uint8   x;
        uint8   y;
    };

    struct test {
        uint8   a;
        struct {
            uint16  c;
        };
        uint8   d : 4;
        Color   e : 4;
        uint8   g;
        uint8   h[2];
        uint8   i[2][2];
        inner   j[2];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test(a=1, d=2, e=cs.Color.RED, g=4)
    obj.c = 5
    assert bytes(obj) == b"\x01\x05\x00\x12\x04" + bytes(10)

    setattr(obj, name, value(cs) if callable(value) else value)
    with pytest.raises(WriteError, match=rf"^Cannot write test\.{path}: ") as exc_info:
        bytes(obj)

    # The traceback doesn't show the errors of the attempts that find the field, only the original error
    assert exc_info.value.__cause__.__context__ is None


def test_structure_write_error_written_once(cs: cstruct, compiled: bool) -> None:
    """Test that a value that can't be written is written once to name its field, also in nested arrays."""
    values = []

    class Invalid(int, BaseType):
        @classmethod
        def _write(cls, stream: BinaryIO, data: int, *, endian: Endianness) -> int:
            values.append(data)
            raise ValueError("Invalid value")

    cs.add_custom_type("Invalid", Invalid, size=1)
    cdef = """
    struct inner {
        Invalid a;
    };

    struct middle {
        inner   b[1];
    };

    struct test {
        uint8   x;
        middle  c[1];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    with pytest.raises(WriteError, match=r"^Cannot write test\.c\[0\]\.b\[0\]\.a: Invalid value$"):
        bytes(cs.test(x=1, c=[cs.middle(b=[cs.inner(a=2)])]))
    assert values == [2]


def test_structure_write_nested_padding(cs: cstruct, compiled: bool) -> None:
    """Test that the padding of an offset in a nested structure is written as a part of that structure."""
    cdef = """
    struct nested {
        uint8   a;
    };
    """
    cs.load(cdef, compiled=compiled)
    cs.nested.add_field("b", cs.uint16, offset=4)

    cdef = """
    struct test {
        uint8   c;
        nested  d;
        uint8   e;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    fh = BytesIO()
    assert cs.test.write(fh, cs.test(c=1, d=cs.nested(a=2, b=3), e=4)) == 8
    assert fh.getvalue() == b"\x01\x02\x00\x00\x00\x03\x00\x04"


@pytest.mark.parametrize(
    ("offset", "expected"),
    [
        # Padding
        (8, b"\x01\x02\x00\x00\x00\x00\x00\x00\x03\x00\x04"),
        # Exactly at the current position
        (5, b"\x01\x02\x00\x00\x00\x03\x00\x04"),
        # Before the current position, writing doesn't go back
        (2, b"\x01\x02\x00\x00\x00\x03\x00\x04"),
    ],
)
def test_structure_write_offset(cs: cstruct, compiled: bool, offset: int, expected: bytes) -> None:
    """Test that fields with an offset get padding if they're ahead of the stream, and that writing doesn't go back."""
    cdef = """
    struct test {
        uint8   a;
        uint32  b;
    };
    """
    cs.load(cdef, compiled=compiled)
    cs.test.add_field("c", cs.uint16, offset=offset)
    cs.test.add_field("d", cs.uint8)

    assert verify_compiled(cs.test, compiled)

    fh = BytesIO()
    assert cs.test.write(fh, cs.test(a=1, b=2, c=3, d=4)) == len(expected)
    assert fh.getvalue() == expected


def test_structure_write_offset_not_packed(cs: cstruct, compiled: bool) -> None:
    """Test that a field with an offset gets padding if it's written using its own type."""
    cdef = """
    struct test {
        uint8   a;
    };
    """
    cs.load(cdef, compiled=compiled)
    cs.test.add_field("b", cs.uint8[2][1], offset=4)
    cs.test.add_field("c", cs.uint8)

    assert verify_compiled(cs.test, compiled)

    fh = BytesIO()
    assert cs.test.write(fh, cs.test(a=1, b=[[2, 3]], c=4)) == 7
    assert fh.getvalue() == b"\x01\x00\x00\x00\x02\x03\x04"


def test_structure_write_offset_after_dynamic_field(cs: cstruct, compiled: bool) -> None:
    """Test that a field with an offset after a dynamic field only gets padding if the dynamic field is short enough."""
    cdef = """
    struct test {
        uint8   n;
        uint8   a[n];
    };
    """
    cs.load(cdef, compiled=compiled)
    cs.test.add_field("b", cs.uint8, offset=4)
    cs.test.add_field("c", cs.uint8, offset=6)
    cs.test.add_field("d", cs.uint8)

    assert verify_compiled(cs.test, compiled)

    # Padding only if the dynamic field is short enough
    fh = BytesIO()
    assert cs.test.write(fh, cs.test(n=1, a=[2], b=3, c=4, d=5)) == 8
    assert fh.getvalue() == b"\x01\x02\x00\x00\x03\x00\x04\x05"

    fh = BytesIO()
    assert cs.test.write(fh, cs.test(n=5, a=[2, 2, 2, 2, 2], b=3, c=4, d=5)) == 9
    assert fh.getvalue() == b"\x05\x02\x02\x02\x02\x02\x03\x04\x05"


def test_structure_write_field_names(cs: cstruct, compiled: bool) -> None:
    """Test that keywords, names of generated parameters and duplicate field names are read, written and created."""
    cdef = """
    struct test {
        uint8   class;
        uint8   from;
        uint8   _;
        uint8   _;
        uint8   self;
        uint8   cls;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    # Only the value of the last of the duplicate fields is kept
    obj = cs.test(b"\x01\x02\x03\x04\x05\x06")
    assert (obj.self, obj.cls) == (5, 6)
    assert bytes(obj) == b"\x01\x02\x00\x04\x05\x06"

    class Subclass(cs.test):
        pass

    assert bytes(Subclass(b"\x01\x02\x03\x04\x05\x06")) == b"\x01\x02\x00\x04\x05\x06"

    assert bytes(cs.test(self=5, cls=6)) == b"\x00\x00\x00\x00\x05\x06"


def test_structure_write_dynamic_duplicate_field(cs: cstruct, compiled: bool) -> None:
    """Test that a dynamic field of which the value isn't kept raises an error, because its size isn't known."""
    cs.load("struct test { uint8 n; uint8 _[n]; uint8 _; };", compiled=compiled)

    with pytest.raises(WriteError, match=r"^Cannot write test\._: Expected a list, got uint8$"):
        bytes(cs.test(b"\x02ab\x03"))


@pytest.mark.parametrize(
    ("packed", "aligned", "expected"),
    [
        (False, 1, ""),
        (True, 1, " __attribute__((packed))"),
        (False, 16, " __attribute__((aligned(16)))"),
        (True, 4, " __attribute__((packed, aligned(4)))"),
    ],
)
def test_cdef_attributes(cs: cstruct, packed: bool, aligned: int, expected: str) -> None:
    """Test that the attributes of a structure are rendered, because its layout is different otherwise."""
    cs.load("struct test { uint8 a; };")
    cs.test.__packed__ = packed
    cs.test.__alignment__ = aligned

    assert cs.test.cdef() == f"struct test {{\n    uint8 a;\n}}{expected};"


def test_structure_normalized_field_name(cs: cstruct, compiled: bool) -> None:
    """Test that a field keeps its name when Python normalizes that name in code, e.g. ``ﬁx`` to ``fix``."""
    cdef = """
    struct test {
        uint8   ﬁx;
        uint8   fix;
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test(b"\x01\x02")
    assert repr(obj) == "<test ﬁx=0x1 fix=0x2>"
    assert bytes(obj) == b"\x01\x02"
    assert obj == cs.test(1, 2)


def test_structure_write_none(cs: cstruct, compiled: bool) -> None:
    """Test that values of ``None`` are written with the default value of their type, for every kind of field."""
    cdef = """
    enum Test : uint8 {
        A = 1
    };

    struct nested {
        uint8 a;
    };

    struct test {
        uint16  b;
        uint24  c;
        Test    d;
        char    e;
        char    f[2];
        wchar   g;
        wchar   h[2];
        uint8   i[2];
        uint24  j[1];
        nested  k;
        uint8   l : 4;
        uint8   m : 4;
        uint8   n[2][1];
    };
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test()
    for field in cs.test.__fields__:
        setattr(obj, field._name, None)

    assert bytes(obj) == bytes(24)


@pytest.mark.parametrize("name", ["dumps", "write"])
def test_structure_method_name_conflict(cs: cstruct, compiled: bool, name: str) -> None:
    """Test that ``bytes(obj)`` and ``len(obj)`` work when a field is named like the ``dumps`` or ``write`` method."""
    cdef = f"""
    struct test {{
        uint8   {name};
        char    b[];
    }};
    """
    cs.load(cdef, compiled=compiled)

    assert verify_compiled(cs.test, compiled)

    obj = cs.test(**{name: 1}, b=b"x")
    assert getattr(obj, name) == 1
    assert bytes(obj) == b"\x01x\x00"
    assert len(obj) == 3


@pytest.mark.skipif(sys.version_info < (3, 12), reason="The buffer protocol of Python classes needs Python 3.12")
def test_buffer(cs: cstruct) -> None:
    """Test that instances support the buffer protocol, with the same bytes as ``bytes(obj)``."""
    cdef = """
    struct test {
        uint8   a;
        char    b[];
    };
    """
    cs.load(cdef)

    fh = BytesIO()
    assert fh.write(cs.test(a=1, b=b"ab")) == 4
    assert fh.getvalue() == b"\x01ab\x00"
