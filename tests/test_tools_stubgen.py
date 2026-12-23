from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING, Any, BinaryIO

import pytest

from dissect.cstruct.declarative import Struct, uint8
from dissect.cstruct.tools import stubgen
from dissect.cstruct.types import BaseType

if TYPE_CHECKING:
    from pathlib import Path

    from dissect.cstruct.cstruct import Endianness, cstruct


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
        pytest.param(
            """
            enum Test { None };
            """,
            """
            class Test(Enum):
                # None = ...
                ...

            """,
            id="only-invalid-names",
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
                TEST: __typing__.Literal[1] = ...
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
            """,
            """
            class cstruct(cstruct):
                INT: __typing__.Literal[1] = ...  # type: ignore
                FLOAT: __builtin__.float = ...
                STRING: __typing__.Literal['hello'] = ...
                BYTES: __typing__.Literal[b'c'] = ...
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
                # load: __typing__.Literal[1] = ...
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
                # None: __typing__.Literal[1] = ...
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
        import builtins as __builtin__
        import typing as __typing__

        import dissect.cstruct as __cs__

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
