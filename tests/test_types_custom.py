from __future__ import annotations

import warnings
from typing import TYPE_CHECKING, Any, BinaryIO

import pytest

from dissect.cstruct.dump import dumps
from dissect.cstruct.exception import DefinitionError, WriteError
from dissect.cstruct.types import BaseType, Int
from dissect.cstruct.types.base import BaseArray
from tests.util import verify_compiled

if TYPE_CHECKING:
    from dissect.cstruct.cstruct import Endianness, cstruct


class EtwPointer(BaseType):
    __type__: type[BaseType]
    __size__: int | None

    @classmethod
    def __default__(cls) -> int:
        return cls.__cs__.uint64.__default__()

    @classmethod
    def _read(
        cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness, **kwargs
    ) -> BaseType:
        return cls.__type__._read(stream, context=context, endian=endian)

    @classmethod
    def _read_0(
        cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness, **kwargs
    ) -> list[BaseType]:
        return cls.__type__._read_0(stream, context=context, endian=endian)

    @classmethod
    def _write(cls, stream: BinaryIO, data: Any, *, endian: Endianness) -> int:
        return cls.__type__._write(stream, data, endian=endian)

    @classmethod
    def as_32bit(cls) -> None:
        cls.__type__ = cls.__cs__.uint32
        cls.__size__ = 4

    @classmethod
    def as_64bit(cls) -> None:
        cls.__type__ = cls.__cs__.uint64
        cls.__size__ = 8


def test_adding_custom_type(cs: cstruct) -> None:
    cs.add_custom_type("EtwPointer", EtwPointer)

    cs.EtwPointer.as_64bit()
    assert cs.EtwPointer.__type__ is cs.uint64
    assert len(cs.EtwPointer) == 8
    assert dumps(cs.EtwPointer(b"\xde\xad\xbe\xef" * 2)) == b"\xde\xad\xbe\xef" * 2
    assert cs.EtwPointer.dumps(0xEFBEADDEEFBEADDE) == b"\xde\xad\xbe\xef" * 2

    cs.EtwPointer.as_32bit()
    assert cs.EtwPointer.__type__ is cs.uint32
    assert len(cs.EtwPointer) == 4
    assert dumps(cs.EtwPointer(b"\xde\xad\xbe\xef" * 2)) == b"\xde\xad\xbe\xef"
    assert cs.EtwPointer.dumps(0xEFBEADDE) == b"\xde\xad\xbe\xef"


def test_using_type_in_struct(cs: cstruct) -> None:
    cs.add_custom_type("EtwPointer", EtwPointer)

    struct_definition = """
    struct test {
        EtwPointer data;
        uint64     data2;
    };
    """

    cs.load(struct_definition)

    cs.EtwPointer.as_64bit()
    with pytest.raises(EOFError):
        # Input too small
        cs.test(b"\xde\xad\xbe\xef" * 3)

    cs.EtwPointer.as_32bit()

    obj = cs.test(b"\xde\xad\xbe\xef" * 3)
    assert obj.data == 0xEFBEADDE
    assert obj.data2 == 0xEFBEADDEEFBEADDE
    assert dumps(obj.data) == b"\xde\xad\xbe\xef"
    assert bytes(obj) == b"\xde\xad\xbe\xef" * 3


def test_custom_default(cs: cstruct) -> None:
    cs.add_custom_type("EtwPointer", EtwPointer)

    cs.EtwPointer.as_64bit()
    assert cs.EtwPointer.__default__() == 0

    cs.EtwPointer.as_32bit()
    assert cs.EtwPointer.__default__() == 0

    assert cs.EtwPointer[1].__default__() == [0]
    assert cs.EtwPointer[None].__default__() == []


def test_custom_write_error(cs: cstruct, compiled: bool) -> None:
    """Test that an error of a custom type that writes with ``dumps()`` names the field, without a second prefix, and
    that an error the custom type raises itself keeps its message.
    """

    class Wrapped(int, BaseType):
        @classmethod
        def _write(cls, stream: BinaryIO, data: int, *, endian: Endianness) -> int:
            return stream.write(cls.__cs__.uleb128.dumps(data))

    class Flags(int, BaseType):
        @classmethod
        def _write(cls, stream: BinaryIO, data: int, *, endian: Endianness) -> int:
            try:
                return stream.write(cls.__cs__.uint8.dumps(data))
            except WriteError as e:
                raise WriteError("Flags must fit in 8 bits") from e

    class Nested(int, BaseType):
        @classmethod
        def _write(cls, stream: BinaryIO, data: int, *, endian: Endianness) -> int:
            return stream.write(cls.__cs__.test.dumps(cls.__cs__.test(b=data)))

    cs.add_custom_type("Wrapped", Wrapped, size=1)
    cs.add_custom_type("Flags", Flags, size=1)
    cs.add_custom_type("Nested", Nested, size=3)
    cdef = """
    struct test {
        uint8   a;
        Wrapped b;
        Flags   c;
    };

    struct outer {
        Nested  d;
    };
    """
    cs.load(cdef, compiled=compiled)

    obj = cs.test(a=1, b=2, c=3)
    assert bytes(obj) == b"\x01\x02\x03"
    assert bytes(cs.outer(d=2)) == b"\x00\x02\x00"

    obj.b = -1
    with pytest.raises(
        WriteError, match=r"^Cannot write test\.b: Attempt to encode a negative integer using unsigned LEB128 encoding$"
    ):
        bytes(obj)

    obj.b = 2
    obj.c = 256
    with pytest.raises(WriteError, match=r"^Cannot write test\.c: Flags must fit in 8 bits$"):
        bytes(obj)

    with pytest.raises(
        WriteError,
        match=r"^Cannot write outer\.d\.b: Attempt to encode a negative integer using unsigned LEB128 encoding$",
    ):
        bytes(cs.outer(d=-1))


def test_custom_deprecated_signature(cs: cstruct) -> None:
    class New(int, BaseType):
        @classmethod
        def _read(cls, stream: BinaryIO, *, context: dict | None = None, endian: Endianness) -> New:
            pass

        @classmethod
        def _write(cls, stream: BinaryIO, data: int, *, endian: Endianness) -> New:
            pass

    class OldRead(int, BaseType):
        @classmethod
        def _read(cls, stream: BinaryIO, context: dict | None = None) -> OldRead:
            pass

    class OldWrite(int, BaseType):
        @classmethod
        def _write(cls, stream: BinaryIO, data: int) -> OldRead:
            pass

    class OldArrayRead(int, BaseType):
        class __ArrayType__(list, BaseArray):
            def _read(cls, stream: BinaryIO, context: dict[str, Any] | None = None) -> list:
                pass

    # No warnings
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        cs.add_custom_type("New", New)

    with pytest.raises(
        DefinitionError, match=r"OldRead is missing the 'endian' keyword-only parameter in its _read method"
    ):
        cs.add_custom_type("OldRead", OldRead)

    with pytest.raises(
        DefinitionError, match=r"OldWrite is missing the 'endian' keyword-only parameter in its _write method"
    ):
        cs.add_custom_type("OldWrite", OldWrite)

    with pytest.raises(
        DefinitionError,
        match=r"OldArrayRead\.__ArrayType__ is missing the 'endian' keyword-only parameter in its _read method",
    ):
        cs.add_custom_type("OldArrayRead", OldArrayRead)

    # The type isn't added
    assert "OldRead" not in cs.types


def test_custom_int_read(cs: cstruct, compiled: bool) -> None:
    """Test that a custom type based on ``Int`` is read with its own ``_read`` method, wherever it's used."""

    class Offset(Int):
        @classmethod
        def _read(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> Offset:
            return cls.__new__(cls, super()._read(stream, context=context, endian=endian) + 100)

    cs.add_custom_type("Offset", Offset, size=2, alignment=2, __signed__=False)
    cdef = """
    enum Kind : Offset { A = 101 };

    union value {
        Offset  a;
        uint16  b;
    };

    struct test {
        Offset  a;
        Offset  b[2];
        Kind    c;
        value   d;
        uint8   e;
    };
    """
    cs.load(cdef, compiled=compiled)

    obj = cs.test(b"\x01\x00\x02\x00\x03\x00\x01\x00\x04\x00\x05")
    assert obj.a == 101
    assert obj.b == [102, 103]
    assert obj.c == cs.Kind.A
    assert obj.d.a == 104
    assert obj.d.b == 4
    assert obj.e == 5

    assert verify_compiled(cs.test, compiled)
