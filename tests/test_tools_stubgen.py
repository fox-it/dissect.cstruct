from __future__ import annotations

import sys
import textwrap
from types import ModuleType
from typing import TYPE_CHECKING, Any, BinaryIO

import pytest

from dissect.cstruct.cstruct import cstruct
from dissect.cstruct.declarative import Struct, uint8
from dissect.cstruct.tools import stubgen
from dissect.cstruct.types import BaseType

if TYPE_CHECKING:
    from pathlib import Path

    from dissect.cstruct.cstruct import Endianness


@pytest.mark.parametrize(
    ("cdef", "expected"),
    [
        pytest.param(
            """
            enum Test {
                A = 1,
                B = 2,
            };
            """,
            """
            class Test(Enum):
                A = ...
                B = ...

            """,
            id="enum",
        ),
        pytest.param(
            """
            enum Test : int8 {
                A = 1,
                B = 2,
            };
            """,
            """
            class Test(Enum):
                A = ...
                B = ...

            """,
            id="enum-int8",
        ),
        pytest.param(
            """
            flag Test {
                A = 1,
                B = 2,
            };
            """,
            """
            class Test(Flag):
                A = ...
                B = ...

            """,
            id="flag",
        ),
        pytest.param(
            """
            enum Test {
                None = 0,
                A = 1,
                class = 2,
            };
            """,
            """
            class Test(Enum):
                # None = ...
                A = ...
                # class = ...

            """,
            id="invalid-name",
        ),
        pytest.param(
            """
            enum Test {
                None = 0,
                True = 1,
            };
            """,
            """
            class Test(Enum):
                # None = ...
                # True = ...
                ...

            """,
            id="only-invalid-names",
        ),
        pytest.param(
            """
            enum Test {
                name = 0,
                value = 1,
                other = 2,
            };
            """,
            """
            class Test(Enum):
                name = ...  # type: ignore
                value = ...  # type: ignore
                other = ...

            """,
            id="name-of-base",
        ),
    ],
)
def test_generate_enum_stub(cs: cstruct, cdef: str, expected: str) -> None:
    cs.load(cdef)

    # We don't want to strip all trailing whitespace in case it's part of the intended expected output
    # So just remove one newline from the final """ block
    stub = stubgen.generate_enum_stub(cs.Test)
    assert stub == textwrap.dedent(expected).lstrip()[:-1]
    compile(stub, "<stub>", "exec")


@pytest.mark.parametrize(
    ("cdef", "expected"),
    [
        pytest.param(
            """
            struct Test {
                uint8 a;
                uint8 b;
                unsigned short c;
            };
            """,
            """
            class Test(Structure):
                a: uint8
                b: uint8
                c: uint16
                @__typing__.overload
                def __init__(self, /, a: uint8 | __builtin__.int | None = ..., b: uint8 | __builtin__.int | None = ..., c: uint16 | __builtin__.int | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="basic",
        ),
        pytest.param(
            """
            struct Test {
                uint8 a[4];
                char b[4];
                wchar c[4];
            };
            """,
            """
            class Test(Structure):
                a: Array[uint8]
                b: CharArray
                c: WcharArray
                @__typing__.overload
                def __init__(self, /, a: Array[uint8] | __builtin__.list[__typing__.Any] | None = ..., b: CharArray | __builtin__.bytes | None = ..., c: WcharArray | __builtin__.str | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="array",
        ),
        pytest.param(
            """
            struct Test {
                uint8 *a;
                uint8 *b[4];
            };
            """,
            """
            class Test(Structure):
                a: Pointer[uint8]
                b: Array[Pointer[uint8]]
                @__typing__.overload
                def __init__(self, /, a: Pointer[uint8] | __builtin__.int | None = ..., b: Array[Pointer[uint8]] | __builtin__.list[__typing__.Any] | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="pointer",
        ),
        pytest.param(
            """
            struct Test {
                uint16 a : 4;
                char b : 4;
                wchar c : 4;
            };
            """,
            """
            class Test(Structure):
                a: uint16
                b: uint8
                c: uint16
                @__typing__.overload
                def __init__(self, /, a: uint16 | __builtin__.int | None = ..., b: uint8 | __builtin__.int | None = ..., c: uint16 | __builtin__.int | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="bitfield",
        ),
        pytest.param(
            """
            struct Test {
                union {
                    uint8 a;
                    uint8 b;
                };
            };
            """,
            """
            class Test(Structure):
                a: uint8
                b: uint8
                class __anonymous_0__(Union):
                    a: uint8
                    b: uint8
                    @__typing__.overload
                    def __init__(self, /, a: uint8 | __builtin__.int | None = ..., b: uint8 | __builtin__.int | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

                @__typing__.overload
                def __init__(self, /, __anonymous_0__: __anonymous_0__ | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="anonymous-nested",
        ),
        pytest.param(
            """
            struct A {
                uint8 q;
            };

            struct Test {
                uint8 a;
                struct A;
            };
            """,
            """
            class Test(Structure):
                a: uint8
                q: uint8
                @__typing__.overload
                def __init__(self, /, a: uint8 | __builtin__.int | None = ..., A: A | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="anonymous-nested-defined",
        ),
        pytest.param(
            """
            struct Test {
                struct {
                    uint8 a;
                } x, y, *p;
            };
            """,
            """
            class Test(Structure):
                class __anonymous_0__(Structure):
                    a: uint8
                    @__typing__.overload
                    def __init__(self, /, a: uint8 | __builtin__.int | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

                x: __anonymous_0__
                y: __anonymous_0__
                p: Pointer[__anonymous_0__]
                @__typing__.overload
                def __init__(self, /, x: __anonymous_0__ | None = ..., y: __anonymous_0__ | None = ..., p: Pointer[__anonymous_0__] | __builtin__.int | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="anonymous-nested-pointer-and-names",
        ),
        pytest.param(
            """
            struct Test {
                void pad[4];
            };
            """,
            """
            class Test(Structure):
                pad: VoidArray
                @__typing__.overload
                def __init__(self, /, pad: VoidArray | __builtin__.list[__typing__.Any] | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="void-array",
        ),
        pytest.param(
            """
            struct Test {
                union {
                    uint8 a;
                    uint8 b;
                } x;
            };
            """,
            """
            class Test(Structure):
                class __anonymous_0__(Union):
                    a: uint8
                    b: uint8
                    @__typing__.overload
                    def __init__(self, /, a: uint8 | __builtin__.int | None = ..., b: uint8 | __builtin__.int | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

                x: __anonymous_0__
                @__typing__.overload
                def __init__(self, /, x: __anonymous_0__ | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="named-nested",
        ),
        pytest.param(
            """
            struct Test {
                struct {
                    uint8 a;
                    uint8 b;
                } x[4];
            };
            """,
            """
            class Test(Structure):
                class __anonymous_0__(Structure):
                    a: uint8
                    b: uint8
                    @__typing__.overload
                    def __init__(self, /, a: uint8 | __builtin__.int | None = ..., b: uint8 | __builtin__.int | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

                x: Array[__anonymous_0__]
                @__typing__.overload
                def __init__(self, /, x: Array[__anonymous_0__] | __builtin__.list[__typing__.Any] | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="named-nested-array",
        ),
        pytest.param(
            """
            struct Test {
                uint8 self;
                uint8 _self;
            };
            """,
            """
            class Test(Structure):
                self: uint8
                _self: uint8
                @__typing__.overload
                def __init__(__self, /, self: uint8 | __builtin__.int | None = ..., _self: uint8 | __builtin__.int | None = ...): ...
                @__typing__.overload
                def __init__(__self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="field-named-self",
        ),
        pytest.param(
            """
            struct Test {
                uint32 bytes;
                uint8 list[2];
                uint8 builtins;
                uint8 overload;
            };
            """,
            """
            class Test(Structure):
                bytes: uint32
                list: Array[uint8]
                builtins: uint8
                overload: uint8
                @__typing__.overload
                def __init__(self, /, bytes: uint32 | __builtin__.int | None = ..., list: Array[uint8] | __builtin__.list[__typing__.Any] | None = ..., builtins: uint8 | __builtin__.int | None = ..., overload: uint8 | __builtin__.int | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="field-named-builtin",
        ),
        pytest.param(
            """
            struct Test {
                uint8 type;
                uint8 None;
                uint8 class;
                uint8 ﬁx;
                uint8 café;
            };
            """,
            """
            class Test(Structure):
                type: uint8
                # None: uint8
                # class: uint8
                # ﬁx: uint8
                café: uint8
                @__typing__.overload
                def __init__(self, /, type: uint8 | __builtin__.int | None = ..., *, café: uint8 | __builtin__.int | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="field-invalid-name",
        ),
        pytest.param(
            """
            struct Test {
                uint8 a;
                uint8 __debug__;
            };
            """,
            """
            class Test(Structure):
                a: uint8
                # __debug__: uint8
                @__typing__.overload
                def __init__(self, /, a: uint8 | __builtin__.int | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="field-invalid-name-last",
        ),
        pytest.param(
            """
            struct Test {
                uint8 write;
                uint8 read;
            };
            """,
            """
            class Test(Structure):
                write: uint8  # type: ignore
                read: uint8
                @__typing__.overload
                def __init__(self, /, write: uint8 | __builtin__.int | None = ..., read: uint8 | __builtin__.int | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="field-name-of-base",
        ),
    ],
)
def test_generate_structure_stub(cs: cstruct, cdef: str, expected: str) -> None:
    cs.load(cdef)

    # We don't want to strip all trailing whitespace in case it's part of the intended expected output
    # So just remove one newline from the final """ block
    stub = stubgen.generate_structure_stub(cs.Test)
    assert stub == textwrap.dedent(expected).lstrip()[:-1]
    compile(stub, "<stub>", "exec")


@pytest.mark.parametrize(
    ("cdef", "expected"),
    [
        pytest.param(
            """
            #define TEST 1

            enum TestEnum {
                A = 1,
                B = 2,
            };

            struct TestStruct {
                uint8 a;
            };
            """,
            """
            class cstruct(cstruct):
                TEST: __typing__.Final = 1
                class TestEnum(Enum):
                    A = ...
                    B = ...

                class TestStruct(Structure):
                    a: cstruct.uint8
                    @__typing__.overload
                    def __init__(self, /, a: cstruct.uint8 | __builtin__.int | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="cstruct-stub",
        ),
        pytest.param(
            """
            typedef struct Test{
                uint8 a;
            } _test;
            """,
            """
            class cstruct(cstruct):
                class Test(Structure):
                    a: cstruct.uint8
                    @__typing__.overload
                    def __init__(self, /, a: cstruct.uint8 | __builtin__.int | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

                _test: __typing__.TypeAlias = Test
            """,  # noqa: E501
            id="alias-stub",
        ),
        pytest.param(
            """
            typedef __u16 __fs16;
            typedef __u32 __fs32;
            typedef __u64 __fs64;

            struct Test {
                __fs16 a;
                __fs32 b;
                __fs64 c;
            };
            """,
            """
            class cstruct(cstruct):
                __fs16: __typing__.TypeAlias = cstruct.uint16
                __fs32: __typing__.TypeAlias = cstruct.uint32
                __fs64: __typing__.TypeAlias = cstruct.uint64
                class Test(Structure):
                    a: cstruct.uint16
                    b: cstruct.uint32
                    c: cstruct.uint64
                    @__typing__.overload
                    def __init__(self, /, a: cstruct.uint16 | __builtin__.int | None = ..., b: cstruct.uint32 | __builtin__.int | None = ..., c: cstruct.uint64 | __builtin__.int | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="typedef-stub",
        ),
        pytest.param(
            """
            #define INT 1
            #define FLOAT 2.0
            #define STRING "hello"
            #define BYTES b'c'
            #define INT64_MIN -0x8000000000000000
            #define HUGE 1e999
            #define double 1.5
            """,
            """
            class cstruct(cstruct):
                INT: __typing__.Final[__builtin__.int] = 1  # type: ignore
                FLOAT: __typing__.Final = 2.0
                STRING: __typing__.Final = 'hello'
                BYTES: __typing__.Final = b'c'
                INT64_MIN: __typing__.Final = -9223372036854775808
                HUGE: __builtin__.float = ...
                double: __typing__.Final[__builtin__.float] = 1.5  # type: ignore
            """,
            id="define-literals",
        ),
        pytest.param(
            """
            enum {
                A = 1,
                B = 2,
            };
            """,
            """
            class cstruct(cstruct):
                A: __builtin__.int = ...
                B: __builtin__.int = ...
            """,
            id="anonymous-enum",
        ),
        pytest.param(
            """
            typedef struct _Test {
                uint8 a;
            } Test, *pTest;

            typedef Test *pTest2;
            """,
            """
            class cstruct(cstruct):
                class _Test(Structure):
                    a: cstruct.uint8
                    @__typing__.overload
                    def __init__(self, /, a: cstruct.uint8 | __builtin__.int | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

                Test: __typing__.TypeAlias = _Test
                pTest: __typing__.TypeAlias = Pointer[cstruct._Test]
                pTest2: __typing__.TypeAlias = Pointer[cstruct._Test]
            """,  # noqa: E501
            id="pointer-alias",
        ),
        pytest.param(
            """
            typedef char Name[4];
            typedef uint8 Data[4];
            typedef uint8 Copy[4];
            """,
            """
            class cstruct(cstruct):
                Name: __typing__.TypeAlias = CharArray
                Data: __typing__.TypeAlias = Array[cstruct.uint8]
                Copy: __typing__.TypeAlias = Array[cstruct.uint8]
            """,
            id="array-alias",
        ),
        pytest.param(
            """
            typedef enum {
                RED,
                GREEN,
            } *PColor, Color;
            """,
            """
            class cstruct(cstruct):
                RED: __builtin__.int = ...
                GREEN: __builtin__.int = ...
                PColor: __typing__.TypeAlias = Pointer[cstruct.Color]
                class Color(Enum):
                    RED = ...
                    GREEN = ...

            """,
            id="typedef-anonymous-enum",
        ),
        pytest.param(
            """
            typedef struct {
                uint8 a;
            } Pair[2];

            struct Test {
                Pair x;
            };
            """,
            """
            class cstruct(cstruct):
                class __anonymous_0__(Structure):
                    a: cstruct.uint8
                    @__typing__.overload
                    def __init__(self, /, a: cstruct.uint8 | __builtin__.int | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

                Pair: __typing__.TypeAlias = Array[cstruct.__anonymous_0__]
                class Test(Structure):
                    x: Array[cstruct.__anonymous_0__]
                    @__typing__.overload
                    def __init__(self, /, x: Array[cstruct.__anonymous_0__] | __builtin__.list[__typing__.Any] | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="array-of-anonymous-alias",
        ),
        pytest.param(
            """
            #define load 1

            struct pointer {
                uint8 a;
            };

            struct Test {
                pointer x;
            };
            """,
            """
            class cstruct(cstruct):
                # load: __typing__.Final = 1
                # class pointer(Structure):
                #     a: cstruct.uint8
                #     @__typing__.overload
                #     def __init__(self, /, a: cstruct.uint8 | __builtin__.int | None = ...): ...
                #     @__typing__.overload
                #     def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

                class Test(Structure):
                    x: Structure
                    @__typing__.overload
                    def __init__(self, /, x: Structure | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="reserved-names",
        ),
        pytest.param(
            """
            #define None 1
            """,
            """
            class cstruct(cstruct):
                # None: __typing__.Final = 1
                ...
            """,
            id="define-invalid-name",
        ),
        pytest.param(
            """
            typedef struct None {
                uint8 a;
            } Test;

            struct Ref {
                None x;
            };
            """,
            """
            class cstruct(cstruct):
                # class None(Structure):
                #     a: cstruct.uint8
                #     @__typing__.overload
                #     def __init__(self, /, a: cstruct.uint8 | __builtin__.int | None = ...): ...
                #     @__typing__.overload
                #     def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

                Test: __typing__.TypeAlias = Structure
                class Ref(Structure):
                    x: Structure
                    @__typing__.overload
                    def __init__(self, /, x: Structure | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="type-invalid-name",
        ),
        pytest.param(
            """
            struct A {
                uint8 a;
            };

            struct Test {
                A x;
            };
            """,
            """
            class cstruct(cstruct):
                class A(Structure):
                    a: cstruct.uint8
                    @__typing__.overload
                    def __init__(self, /, a: cstruct.uint8 | __builtin__.int | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

                class Test(Structure):
                    x: cstruct.A
                    @__typing__.overload
                    def __init__(self, /, x: cstruct.A | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="reference other struct",
        ),
        pytest.param(
            """
            struct A {
                uint8 a;
            };

            struct Test {
                A x[4];
            };
            """,
            """
            class cstruct(cstruct):
                class A(Structure):
                    a: cstruct.uint8
                    @__typing__.overload
                    def __init__(self, /, a: cstruct.uint8 | __builtin__.int | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

                class Test(Structure):
                    x: Array[cstruct.A]
                    @__typing__.overload
                    def __init__(self, /, x: Array[cstruct.A] | __builtin__.list[__typing__.Any] | None = ...): ...
                    @__typing__.overload
                    def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            """,  # noqa: E501
            id="reference other struct array",
        ),
    ],
)
def test_generate_cstruct_stub(cs: cstruct, cdef: str, expected: str) -> None:
    cs.load(cdef)

    # We don't want to strip all trailing whitespace in case it's part of the intended expected output
    # So just remove one newline from the final """ block
    stub = stubgen.generate_cstruct_stub(cs)
    assert stub == textwrap.dedent(expected).lstrip()[:-1]
    compile(stub, "<stub>", "exec")


def test_generate_cstruct_stub_empty(cs: cstruct) -> None:
    expected = """
    class cstruct(cstruct):
        ...
    """

    assert stubgen.generate_cstruct_stub(cs) == textwrap.dedent(expected).strip()


def test_generate_cstruct_stub_base_not_exported(cs: cstruct) -> None:
    """Test that a type refers to the closest base class that dissect.cstruct exports, e.g. of a custom type."""

    class Custom(BaseType):
        @classmethod
        def _read(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> int:
            return stream.read(1)[0]

    cs.add_custom_type("Custom", Custom, 1)

    class Node(Struct, cs=cs):
        a: uint8

    expected = """
    class cstruct(cstruct):
        class Custom(BaseType): ...

        class Node(Structure):
            a: cstruct.uint8
            @__typing__.overload
            def __init__(self, /, a: cstruct.uint8 | __builtin__.int | None = ...): ...
            @__typing__.overload
            def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...
    """  # noqa: E501

    assert stubgen.generate_cstruct_stub(cs) == textwrap.dedent(expected).strip() + "\n"


def test_generate_file_stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    test_content = """
        from dissect.cstruct import cstruct

        structure_def = \"\"\"
        struct Test {
            uint32  a;
            uint32  b;
        };
        \"\"\"

        c_structure = cstruct().load(structure_def)
    """
    test_file = tmp_path.joinpath("stub.py")
    test_file.write_text(textwrap.dedent(test_content).strip())

    expected = """
        # Generated by cstruct-stubgen
        # ruff: noqa: PYI053, PYI054, RUF100
        import builtins as __builtin__
        import typing as __typing__

        import dissect.cstruct as __cs__

        structure_def: __builtin__.str

        class _c_structure(__cs__.cstruct):
            class Test(__cs__.Structure):
                a: _c_structure.uint32
                b: _c_structure.uint32
                @__typing__.overload
                def __init__(self, /, a: _c_structure.uint32 | __builtin__.int | None = ..., b: _c_structure.uint32 | __builtin__.int | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

        # Technically `c_structure` is an instance of `_c_structure`, but then we can't use it in type hints
        c_structure: __typing__.TypeAlias = _c_structure
    """  # noqa: E501

    assert stubgen.generate_file_stub(test_file, tmp_path) == textwrap.dedent(expected).lstrip()

    assert stubgen.generate_file_stub(tmp_path.joinpath("unknown.py"), tmp_path) == ""

    with monkeypatch.context() as m:
        caplog.set_level("DEBUG")
        for path in [tmp_path, test_file]:
            m.setattr("sys.argv", ["cstruct-stubgen", str(path)])

            stub_file = test_file.with_suffix(".pyi")
            stub_file.unlink(missing_ok=True)
            caplog.clear()

            stubgen.main()
            assert stubgen.generate_file_stub(test_file, tmp_path) == stub_file.read_text()
            assert f"Writing stub of file {test_file.resolve()} to {stub_file.name}" in caplog.text

        m.setattr("sys.argv", ["cstruct-stubgen", str(tmp_path.joinpath("unknown.py"))])
        caplog.clear()

        stubgen.main()
        assert stubgen.generate_file_stub(test_file, tmp_path) == stub_file.read_text()
        assert caplog.text == ""


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param("None", "__typing__.Any | None", id="none"),
        pytest.param("True", "__builtin__.bool", id="bool"),
        pytest.param("0x41", "__typing__.Final = 0x41", id="int"),
        pytest.param("-0x41", "__typing__.Final = -0x41", id="int-negative"),
        pytest.param("2 * 256", "__builtin__.int", id="int-computed"),
        pytest.param("~0", "__builtin__.int", id="int-inverted"),
        pytest.param("1.5", "__typing__.Final = 1.5", id="float"),
        pytest.param("3 / 2", "__builtin__.float", id="float-computed"),
        pytest.param("'a'", "__typing__.Final = 'a'", id="str"),
        pytest.param("'a' * 2", "__builtin__.str", id="str-computed"),
        pytest.param("b'\\x41'", "__typing__.Final = b'\\x41'", id="bytes"),
        pytest.param("(b'a'\n  b'b')", "__builtin__.bytes", id="bytes-multiline"),
        pytest.param("(1, 'a')", "__builtin__.tuple[__builtin__.int, __builtin__.str]", id="tuple"),
        pytest.param("()", "__builtin__.tuple[()]", id="tuple-empty"),
        pytest.param("[1, 2, None]", "__builtin__.list[None | __builtin__.int]", id="list"),
        pytest.param("[]", "__builtin__.list[__typing__.Any]", id="list-empty"),
        pytest.param("{1, 2.5}", "__builtin__.set[__builtin__.float | __builtin__.int]", id="set"),
        pytest.param("frozenset({1})", "__builtin__.frozenset[__builtin__.int]", id="frozenset"),
        pytest.param("{1: ['a']}", "__builtin__.dict[__builtin__.int, __builtin__.list[__builtin__.str]]", id="dict"),
        pytest.param("c_test.Color.RED", "_c_test.Color", id="enum-member"),
        pytest.param("c_test.ANONYMOUS", "__builtin__.int", id="anonymous-enum-member"),
        pytest.param("c_test.uint16(1)", "_c_test.uint16", id="type-instance"),
        pytest.param("[c_test.uint8]", "__builtin__.list[__builtin__.type[_c_test.uint8]]", id="list-of-types"),
        pytest.param("c_test.Color", "__typing__.TypeAlias = _c_test.Color", id="type"),
        pytest.param("c_test.Color[2]", "__typing__.TypeAlias = __cs__.Array[_c_test.Color]", id="type-array"),
    ],
)
def test_generate_file_stub_variable(value: str, expected: str, tmp_path: Path) -> None:
    """Test the type hint of a variable next to the cstruct instance."""
    cdef = "enum Color { RED }; enum { ANONYMOUS };"
    test_file = tmp_path.joinpath("stub.py")
    test_file.write_text(f"from dissect.cstruct import cstruct\nc_test = cstruct().load({cdef!r})\nVALUE = {value}\n")

    stub = stubgen.generate_file_stub(test_file, tmp_path)
    assert stub.splitlines()[-1] == f"VALUE: {expected}"
    compile(stub, "<stub>", "exec")


@pytest.mark.parametrize(
    ("annotation", "value", "expected"),
    [
        pytest.param("int | None", "0x41", "__builtin__.int | None", id="union"),
        pytest.param(
            "dict[str, tuple[int, ...]]",
            "{}",
            "__builtin__.dict[__builtin__.str, __builtin__.tuple[__builtin__.int, ...]]",
            id="generic",
        ),
        pytest.param("Any", "0x41", "__builtin__.int", id="imported"),
        pytest.param("'int | Any'", "0x41", "__builtin__.int", id="string"),
        pytest.param("Final", "0x41", "__typing__.Final = 0x41", id="final"),
        pytest.param("typing.Final", "0x41", "__typing__.Final = 0x41", id="final-module"),
        pytest.param("Final", "2 * 256", "__builtin__.int", id="final-computed"),
        pytest.param("Final[float]", "1", "__typing__.Final[__builtin__.float]", id="final-type"),
        pytest.param("Final[Any]", "0x41", "__builtin__.int", id="final-imported"),
    ],
)
def test_generate_file_stub_annotation(annotation: str, value: str, expected: str, tmp_path: Path) -> None:
    """Test that a variable keeps an annotation that only uses ``Final`` and built-in types."""
    test_file = tmp_path.joinpath("stub.py")
    test_file.write_text(
        "import typing\n"
        "from typing import Any, Final\n"
        "import dissect.cstruct as module\n"
        "c_test = module.cstruct()\n"
        f"VALUE: {annotation} = {value}\n"
    )

    assert stubgen.generate_file_stub(test_file, tmp_path).splitlines()[-1] == f"VALUE: {expected}"


def test_generate_file_stub_names(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Test that the stub has the names that the module defines, with the blank lines between them."""
    test_content = """
        import stat
        from uuid import UUID

        from dissect.cstruct import BaseType, cstruct
        from dissect.cstruct.declarative import Struct, uint8

        __all__ = ["c_test"]

        try:
            import does_not_exist

            HAS_MODULE = True
        except ImportError:
            HAS_MODULE = False

        c_test = cstruct()
        c_alias = c_test
        A = 1

        B, C = 2, 3
        counter = 0
        replaced = 1
        from os import sep as replaced
        loop = []
        loop.append(loop)

        # The blank line in the value is not between names
        D = [

            4,
        ]
        E = [stat for stat in (5, 6)]
        F = 7
        del F

        def example_function():
            global counter
            counter = UUID = 8

        class ExampleClass:
            UUID = 9

        class CustomType(BaseType):
            pass

        class Test(Struct, cs=c_test):
            a: uint8

        class TestMethod(Struct, cs=c_test):
            a: uint8

            def method(self):
                pass

        GUID = UUID(int=10)

        if A:
            if B:
                c_nested = cstruct()
            uint8_alias = c_nested.uint8
    """
    test_file = tmp_path.joinpath("stub.py")
    test_file.write_text(textwrap.dedent(test_content))

    expected = """
        # Generated by cstruct-stubgen
        # ruff: noqa: PYI053, PYI054, RUF100
        import builtins as __builtin__
        import typing as __typing__

        import dissect.cstruct as __cs__

        HAS_MODULE: __builtin__.bool

        class _c_test(__cs__.cstruct):
            class Test(__cs__.Structure):
                a: _c_test.uint8
                @__typing__.overload
                def __init__(self, /, a: _c_test.uint8 | __builtin__.int | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

            class TestMethod(__cs__.Structure):
                a: _c_test.uint8
                @__typing__.overload
                def __init__(self, /, a: _c_test.uint8 | __builtin__.int | None = ...): ...
                @__typing__.overload
                def __init__(self, fh: __builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO, /): ...

        # Technically `c_test` is an instance of `_c_test`, but then we can't use it in type hints
        c_test: __typing__.TypeAlias = _c_test
        c_alias: __typing__.TypeAlias = _c_test
        A: __typing__.Final = 1

        B: __builtin__.int
        C: __builtin__.int
        counter: __builtin__.int
        replaced: __builtin__.str
        loop: __typing__.Any

        D: __builtin__.list[__builtin__.int]
        E: __builtin__.list[__builtin__.int]

        Test: __typing__.TypeAlias = _c_test.Test

        TestMethod: __typing__.TypeAlias = _c_test.TestMethod

        GUID: __typing__.Any

        uint8_alias: __typing__.TypeAlias = _c_nested.uint8

        class _c_nested(__cs__.cstruct):
            ...

        # Technically `c_nested` is an instance of `_c_nested`, but then we can't use it in type hints
        c_nested: __typing__.TypeAlias = _c_nested
    """  # noqa: E501

    assert stubgen.generate_file_stub(test_file, tmp_path) == textwrap.dedent(expected).lstrip()
    assert caplog.messages == [
        f"Unable to determine the type of loop in {test_file}, using Any",
        f"Skipping example_function in {test_file}, functions and classes have to be added to the stub manually",
        f"Skipping ExampleClass in {test_file}, functions and classes have to be added to the stub manually",
        f"Skipping CustomType in {test_file}, functions and classes have to be added to the stub manually",
        f"Skipping the methods of TestMethod in {test_file}, they have to be added to the stub manually",
        f"Unable to determine the type of GUID in {test_file}, using Any",
    ]


def test_generate_file_stub_hex_define(tmp_path: Path) -> None:
    """Test that a define keeps its hexadecimal number, if that is the value of the constant."""
    test_content = """
        from dissect.cstruct import cstruct

        first_def = \"\"\"
        #define A 0x0041
        #define B 0XfFuL
        #define C 0x40 + 1
        #define D 65
        #define INT 0x41
        \"\"\"
        second_def = "#define A 0x42"

        c_first = cstruct().load(first_def)
        c_second = cstruct().load(second_def)
    """
    test_file = tmp_path.joinpath("stub.py")
    test_file.write_text(textwrap.dedent(test_content))

    stub = stubgen.generate_file_stub(test_file, tmp_path)
    assert [line.strip() for line in stub.splitlines() if line.startswith("    ")] == [
        "A: __typing__.Final = 0x0041",
        "B: __typing__.Final = 0XfF",
        "C: __typing__.Final = 65",
        "D: __typing__.Final = 65",
        "INT: __typing__.Final[__builtin__.int] = 0x41  # type: ignore",
        "A: __typing__.Final = 0x42",
    ]


def test_main_encoding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that a stub is written as UTF-8, also if that isn't the encoding of the system."""
    test_file = tmp_path.joinpath("stub.py")
    test_file.write_bytes("from dissect.cstruct import cstruct\nc_test = cstruct()\nNAME = 'é'\n".encode())
    monkeypatch.setattr("sys.argv", ["cstruct-stubgen", str(test_file)])

    stubgen.main()
    assert test_file.with_suffix(".pyi").read_bytes().splitlines()[-1] == "NAME: __typing__.Final = 'é'".encode()


def test_generate_file_stub_name_clash(tmp_path: Path) -> None:
    """Test that the generated classes don't use a name of the module or of each other."""
    test_file = tmp_path.joinpath("stub.py")
    test_file.write_text(
        "from dissect.cstruct import cstruct\n_c_b = 1\n_c_a = cstruct()\nc_a = cstruct()\nc_b = cstruct()\n"
    )

    expected = """
        _c_b: __typing__.Final = 1

        class __c_a(__cs__.cstruct):
            ...

        # Technically `_c_a` is an instance of `__c_a`, but then we can't use it in type hints
        _c_a: __typing__.TypeAlias = __c_a

        class ___c_a(__cs__.cstruct):
            ...

        # Technically `c_a` is an instance of `___c_a`, but then we can't use it in type hints
        c_a: __typing__.TypeAlias = ___c_a

        class __c_b(__cs__.cstruct):
            ...

        # Technically `c_b` is an instance of `__c_b`, but then we can't use it in type hints
        c_b: __typing__.TypeAlias = __c_b
    """

    _, stub = stubgen.generate_file_stub(test_file, tmp_path).split("import dissect.cstruct as __cs__\n")
    assert stub == textwrap.dedent(expected)


@pytest.mark.parametrize(
    "content",
    [
        pytest.param("c_test = cstruct()\nraise ValueError", id="import-error"),
        pytest.param("c_test = cstruct()\nraise SystemExit", id="import-exit"),
        pytest.param("A = 1", id="no-cstruct"),
        pytest.param("from other import c_other\nA = 1", id="imported-cstruct"),
    ],
)
def test_generate_file_stub_no_stub(content: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that a module that fails to import, or doesn't define a cstruct instance, has no stub."""
    other = ModuleType("other")
    other.c_other = cstruct()
    monkeypatch.setitem(sys.modules, "other", other)

    test_file = tmp_path.joinpath("stub.py")
    test_file.write_text(f"from dissect.cstruct import cstruct\n{content}\n")

    assert stubgen.generate_file_stub(test_file, tmp_path) == ""
