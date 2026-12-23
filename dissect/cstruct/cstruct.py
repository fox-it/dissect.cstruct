from __future__ import annotations

import copy
import ctypes as _ctypes
import inspect
import struct
import sys
import types
import warnings
from functools import cached_property, lru_cache, update_wrapper
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Literal, TypeVar, cast

from dissect.cstruct.exception import DefinitionError, ResolveError
from dissect.cstruct.expression import Expression
from dissect.cstruct.parser import CStyleParser
from dissect.cstruct.types import (
    LEB128,
    BaseArray,
    BaseType,
    Char,
    Enum,
    Field,
    Flag,
    Int,
    Packed,
    Pointer,
    Structure,
    Union,
    Void,
    Wchar,
)
from dissect.cstruct.types.base import normalize_endianness
from dissect.cstruct.types.structure import _render_define, _render_definition

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import TypeAlias

    from dissect.cstruct.types import Array


T = TypeVar("T", bound=BaseType)

AllowedEndianness: TypeAlias = Literal["little", "big", "network", "<", ">", "!", "@", "="]
Endianness: TypeAlias = Literal["<", ">", "!", "@", "="]


class cstruct:
    """Main class of cstruct. All types are registered in here.

    Args:
        endian: The endianness to use when parsing (little, big, network, <, >, !, @ or =).
        pointer: The pointer type to use for pointers.
    """

    DEF_CSTYLE = 1
    DEF_LEGACY = 2

    def __init__(self, load: str = "", *, endian: AllowedEndianness = "<", pointer: str | None = None):
        self.endian = endian

        self.consts: dict[str, int | str | bytes] = {}
        self.types: dict[str, type[BaseType]] = {}
        self.includes: list[str] = []

        # fmt: off
        initial_types = {
            # Internal types
            "int8": self._make_packed_type("int8", "b", int),
            "uint8": self._make_packed_type("uint8", "B", int),
            "int16": self._make_packed_type("int16", "h", int),
            "uint16": self._make_packed_type("uint16", "H", int),
            "int32": self._make_packed_type("int32", "i", int),
            "uint32": self._make_packed_type("uint32", "I", int),
            "int64": self._make_packed_type("int64", "q", int),
            "uint64": self._make_packed_type("uint64", "Q", int),
            "float16": self._make_packed_type("float16", "e", float),
            "float": self._make_packed_type("float", "f", float),
            "double": self._make_packed_type("double", "d", float),
            "char": self._make_type("char", (Char,), 1),
            "wchar": self._make_type("wchar", (Wchar,), 2),

            "int24": self._make_int_type("int24", 3, True, alignment=4),
            "uint24": self._make_int_type("uint24", 3, False, alignment=4),
            "int48": self._make_int_type("int48", 6, True, alignment=8),
            "uint48": self._make_int_type("uint48", 6, False, alignment=8),
            "int128": self._make_int_type("int128", 16, True, alignment=16),
            "uint128": self._make_int_type("uint128", 16, False, alignment=16),

            "uleb128": self._make_type("uleb128", (LEB128,), None, attrs={"__signed__": False}),
            "ileb128": self._make_type("ileb128", (LEB128,), None, attrs={"__signed__": True}),

            "void": self._make_type("void", (Void,), 0),

            # Common C types not covered by internal types
            "signed char": "int8",
            "unsigned char": "char",
            "short": "int16",
            "signed short": "int16",
            "unsigned short": "uint16",
            "int": "int32",
            "signed int": "int32",
            "unsigned int": "uint32",
            "long": "int32",
            "signed long": "int32",
            "unsigned long": "uint32",
            "long long": "int64",
            "signed long long": "int64",
            "unsigned long long": "uint64",

            # Other convenience types
            "u8": "uint8",
            "u16": "uint16",
            "u32": "uint32",
            "u64": "uint64",
            "u128": "uint128",
            "__u8": "uint8",
            "__u16": "uint16",
            "__u32": "uint32",
            "__u64": "uint64",
            "__u128": "uint128",
            "uchar": "uint8",
            "ushort": "uint16",
            "uint": "uint32",
            "ulong": "uint32",

            # Windows types
            "BYTE": "uint8",
            "CHAR": "char",
            "SHORT": "int16",
            "WORD": "uint16",
            "DWORD": "uint32",
            "LONG": "int32",
            "LONG32": "int32",
            "LONG64": "int64",
            "LONGLONG": "int64",
            "QWORD": "uint64",
            "OWORD": "uint128",
            "WCHAR": "wchar",

            "UCHAR": "uint8",
            "USHORT": "uint16",
            "ULONG": "uint32",
            "ULONG64": "uint64",
            "ULONGLONG": "uint64",

            "INT": "int32",
            "INT8": "int8",
            "INT16": "int16",
            "INT32": "int32",
            "INT64": "int64",
            "INT128": "int128",

            "UINT": "uint32",
            "UINT8": "uint8",
            "UINT16": "uint16",
            "UINT32": "uint32",
            "UINT64": "uint64",
            "UINT128": "uint128",

            "__int8": "int8",
            "__int16": "int16",
            "__int32": "int32",
            "__int64": "int64",
            "__int128": "int128",

            "unsigned __int8": "uint8",
            "unsigned __int16": "uint16",
            "unsigned __int32": "uint32",
            "unsigned __int64": "uint64",
            "unsigned __int128": "uint128",

            "wchar_t": "wchar",

            # GNU C types
            "int8_t": "int8",
            "int16_t": "int16",
            "int32_t": "int32",
            "int64_t": "int64",
            "int128_t": "int128",

            "uint8_t": "uint8",
            "uint16_t": "uint16",
            "uint32_t": "uint32",
            "uint64_t": "uint64",
            "uint128_t": "uint128",

            # IDA types
            "_BYTE": "uint8",
            "_WORD": "uint16",
            "_DWORD": "uint32",
            "_QWORD": "uint64",
            "_OWORD": "uint128",
        }
        # fmt: on

        for name, type_ in initial_types.items():
            self.add_type(name, type_)

        pointer = pointer or ("uint64" if sys.maxsize > 2**32 else "uint32")
        self.pointer: type[BaseType] = self.resolve(pointer)
        self._anonymous_count = 0

        # Array types are frequently created at runtime (e.g. ``cs.uint32[count]``), so cache them per instance
        self._make_array_cached = lru_cache(maxsize=4096)(self._make_array_cached)

        if load:
            self.load(load)

    def __getattr__(
        self, attr: str
    ) -> (
        type[
            LEB128
            | BaseType
            | Char
            | Enum
            | Flag
            | Int
            | Packed[_int]
            | Packed[_float]
            | Pointer
            | Structure
            | Union
            | Void
            | Wchar
        ]
        | _int
        | str
        | bytes
    ):
        try:
            return self.consts[attr]
        except KeyError:
            pass

        try:
            return self.types[attr]
        except KeyError:
            pass

        raise AttributeError(f"'{type(self).__name__}' object has no attribute {attr!r}")

    def __copy__(self) -> cstruct:
        cs = cstruct(endian=self.endian)
        cs._anonymous_count = self._anonymous_count
        cs.includes = self.includes.copy()

        # Copy the types as new classes, including the unregistered types they refer to
        copies = {}
        for name, type_ in self.types.items():
            cs.add_type(name, cs._copy_type(type_, copies), replace=True)
        cs.pointer = cs._copy_type(self.pointer, copies)

        for name, value in self.consts.items():
            cs.add_const(name, value)

        return cs

    def _copy_type(self, type_: type[BaseType], copies: dict[type[BaseType], type[BaseType]]) -> type[BaseType]:
        if type_ in copies:
            return copies[type_]

        if issubclass(type_, (Enum, Flag)):
            # Enum classes with members can't be created from their namespace
            factory = self._make_flag if issubclass(type_, Flag) else self._make_enum
            values = {name: member.value for name, member in type_.__members__.items()}
            copies[type_] = factory(type_.__name__, self._copy_type(type_.__type__, copies), values)
            # Members of the copy compare equal to the members of the original
            copies[type_].__original__ = type_.__original__
            return copies[type_]

        # A type is registered before its subclasses, e.g. a declarative structure, so the copy of its base exists
        bases = tuple(copies.get(base, base) for base in type_.__bases__)

        # The namespace of a class doesn't hold its qualified name, e.g. of a declarative structure in a function
        # Methods that use super() refer to their class with a cell, which is set to the copy once that exists
        cell = types.CellType()
        attrs = {name: _rebind_class(value, type_, cell) for name, value in vars(type_).items()}
        attrs["__qualname__"] = type_.__qualname__

        # Register the copy before copying the types it refers to, so that a structure can point to itself
        if issubclass(type_, Structure):
            attrs["__members__"] = []

        new_type = copies[type_] = self._make_type(
            type_.__name__,
            bases,
            type_.__size__,
            alignment=type_.__alignment__,
            attrs=attrs,
        )
        cell.cell_contents = new_type

        if issubclass(type_, (BaseArray, Pointer)):
            new_type.__type__ = self._copy_type(type_.__type__, copies)

        if issubclass(type_, Structure):
            new_type.__fields__ = [
                Field(field.name, self._copy_type(field.type, copies), field.bits, field.defined_offset)
                for field in type_.__fields__
            ]
            new_type.commit()

        return new_type

    # Hidden from type checkers, which otherwise accept assigning any attribute, e.g. a misspelled one
    if not TYPE_CHECKING:

        def __setattr__(self, name: str, value: Any) -> None:
            # Normalize ``endian`` when it's set, so ``cs.endian = "big"`` works like the ``endian`` argument.
            # This is done in __setattr__ because ``cs.endian`` is read on every parse, so this keeps reading fast.
            # All alternatives cause slowdowns when reading (property, descriptor)
            if name == "endian":
                value = normalize_endianness(value)
            super().__setattr__(name, value)

    def _next_anonymous(self) -> str:
        name = f"__anonymous_{self._anonymous_count}__"
        self._anonymous_count += 1
        return name

    def _add_attr(self, name: str, value: Any) -> None:
        # Names that collide with the cstruct class (e.g. a struct named ``load``) are not set as attributes
        # to avoid breaking the instance. They remain accessible through ``resolve`` and the type dicts.
        if name in _RESERVED_NAMES:
            return
        setattr(self, name, value)

    def add_type(self, name: str, type_: type[BaseType] | str, replace: bool = False) -> None:
        """Add a type or type alias.

        Only use this method when creating type aliases or adding already bound types.
        All types will be resolved to their actual type objects prior to being added.

        Args:
            name: Name of the type to be added.
            type_: The type to be added. Can be a str reference to another type or a compatible type class.
                   If a str is given, it will be resolved to the actual type object.
            replace: Whether to replace the type if it already exists.

        Raises:
            DefinitionError: If the type already exists.
        """
        typeobj = self.resolve(type_)
        if not replace and (existing := self.types.get(name)) is not None and existing is not typeobj:
            raise DefinitionError(f"Duplicate type: {name}")

        self.types[name] = typeobj
        self._add_attr(name, typeobj)

    addtype = add_type

    def add_custom_type(
        self,
        name: str,
        type_: type[BaseType],
        size: _int | None = None,
        alignment: _int | None = None,
        **kwargs,
    ) -> None:
        """Add a custom type.

        Use this method to add custom types to this cstruct instance. This is largely a convenience method for
        the internal :func:`_make_type` method, which binds a class to this cstruct instance.

        Args:
            name: Name of the type to be added.
            type_: The type to be added.
            size: The size of the type.
            alignment: The alignment of the type.
            **kwargs: Additional attributes to add to the type.

        Raises:
            DefinitionError: If a ``_read`` or ``_write`` method of the type is missing the ``endian`` parameter.
        """
        # In cstruct 5.0 we changed the function signature of _read and _write
        # Check if the function signature is compatible, because the type fails on every read and write otherwise
        for type_to_check in (type_, type_.__ArrayType__):
            type_name = type_.__name__ + (
                f".{type_.__ArrayType__.__name__}" if type_to_check is type_.__ArrayType__ else ""
            )

            for method in ("_read", "_read_array", "_read_0", "_write", "_write_array", "_write_0"):
                if not hasattr(type_to_check, method):
                    continue

                signature = inspect.signature(getattr(type_to_check, method))

                if "endian" not in signature.parameters:
                    raise DefinitionError(
                        f"Custom type {type_name} is missing the 'endian' keyword-only parameter in its {method} method. "  # noqa: E501
                        "Please refer to the changelog of dissect.cstruct 5.0 for more information."
                    )

        self.add_type(name, self._make_type(name, (type_,), size, alignment=alignment, attrs=kwargs))

    def add_const(self, name: str, value: Any) -> None:
        """Add a constant value.

        Args:
            name: Name of the constant to be added.
            value: The value of the constant.
        """
        self.consts[name] = value
        self._add_attr(name, value)

    def del_const(self, name: str) -> None:
        """Delete a constant value.

        Args:
            name: Name of the constant to be deleted.

        Raises:
            KeyError: If the constant does not exist.
        """
        del self.consts[name]
        self.__dict__.pop(name, None)

    def load(self, definition: str, deftype: _int | None = None, **kwargs) -> cstruct:
        """Parse structures from the given definitions using the given definition type.

        Definitions can be parsed using different parsers. Currently, there's
        only one supported parser - DEF_CSTYLE. Parsers can add types and
        modify this cstruct instance. Arguments can be passed to parsers
        using ``kwargs``.

        Args:
            definition: The definition to parse.
            deftype: The definition type to parse the definitions with.
            **kwargs: Keyword arguments for parsers.
        """
        deftype = deftype or cstruct.DEF_CSTYLE

        if deftype == cstruct.DEF_CSTYLE:
            CStyleParser(self, **kwargs).parse(definition)
        else:
            raise ValueError(f"Unknown definition type: {deftype}")

        return self

    def loadfile(self, path: str, deftype: _int | None = None, **kwargs) -> None:
        """Load structure definitions from a file.

        The given path will be read and parsed using the :meth:`~cstruct.load` function.

        Args:
            path: The path to load definitions from.
            deftype: The definition type to parse the definitions with.
            **kwargs: Keyword arguments for parsers.
        """
        with Path(path).open() as fh:
            self.load(fh.read(), deftype, **kwargs)

    def cdef(self) -> str:
        """Render all constants, structure, union, enum and flag definitions back to their C-style definitions.

        Note that the result is semantically equivalent to the original definitions, but not necessarily identical.

        Returns:
            The C-style definitions as a string.
        """
        empty = cstruct()

        blocks = []

        defines = []
        for name, value in self.consts.items():
            if name in empty.consts:
                continue

            defines.append(_render_define(name, value))

        if defines:
            blocks.append("\n".join(defines))

        # A nested type is defined where it's first used, e.g. struct inner in struct outer { struct inner { ... } a; };
        known = set()
        for name, typedef in self.types.items():
            if name in empty.types or not isinstance(typedef, type):
                continue

            if not issubclass(typedef, (Structure, Enum, Flag, BaseArray)):
                continue

            if typedef.__name__ == name and typedef in known:
                continue

            blocks.append(_render_definition(typedef, name, known))

        return "\n\n".join(blocks)

    def read(self, name: str, stream: BinaryIO) -> Any:
        """Parse data using a given type.

        Args:
            name: Type name to read.
            stream: File-like object or byte string to parse.

        Returns:
            The parsed data.
        """
        return self.resolve(name).read(stream)

    def resolve(self, name: type[BaseType] | str) -> type[BaseType]:
        """Resolve a type name to get the actual type object.

        Types can be referenced using different names. When we want
        the actual type object, we need to resolve these references.

        Args:
            name: Type name to resolve.

        Returns:
            The resolved type object.

        Raises:
            ResolveError: If the type can't be resolved.
        """
        if not isinstance(name, str):
            return name

        try:
            return self.types[name]
        except KeyError:
            raise ResolveError(f"Unknown type {name}") from None

    def copy(self, *, endian: AllowedEndianness | None = None) -> cstruct:
        """Create a copy of this cstruct instance.

        Args:
            endian: The endianness of the copy (little, big, network, <, >, !, @ or =).
                    When omitted, the copy has the endianness of this instance.

        Returns:
            A new cstruct instance with the same types and settings as this one.
        """
        cs = copy.copy(self)
        if endian is not None:
            cs.endian = endian
        return cs

    def _make_type(
        self,
        name: str,
        bases: Iterable[object],
        size: _int | None,
        *,
        alignment: _int | None = None,
        attrs: dict[str, Any] | None = None,
    ) -> type[BaseType]:
        """Create a new type class bound to this cstruct instance.

        All types are created using this method. This method automatically binds the type to this cstruct instance.
        """
        attrs = attrs or {}
        attrs.update(
            {
                "__cs__": self,
                "__size__": size,
                "__dynamic__": size is None,
                "__alignment__": alignment or size,
            }
        )
        return types.new_class(name, bases, {}, lambda ns: ns.update(attrs))

    def _make_array(self, type_: T, num_entries: _int | Expression | None) -> type[Array[T]]:
        if isinstance(num_entries, Expression):
            # Only created when parsing a definition, so no point in caching
            return self._make_array_type(type_, num_entries)

        # Structures can be dynamically modified, so include the size and alignment in the cache key
        return self._make_array_cached(type_, num_entries, type_.__size__, type_.__alignment__)

    def _make_array_cached(
        self, type_: T, num_entries: _int | None, size: _int | None, alignment: _int
    ) -> type[Array[T]]:
        return self._make_array_type(type_, num_entries)

    def _make_array_type(self, type_: T, num_entries: _int | Expression | None) -> type[Array[T]]:
        null_terminated = False
        if num_entries is None:
            null_terminated = True
            size = None
        elif isinstance(num_entries, Expression):
            size = None
        elif num_entries < 0:
            raise DefinitionError(f"Array size must not be negative: {num_entries}")
        elif type_.__dynamic__:
            size = None
        else:
            size = num_entries * type_.__size__

        name = f"{type_.__name__}[]" if null_terminated else f"{type_.__name__}[{num_entries}]"

        bases = (type_.__ArrayType__,)

        attrs = {
            "__type__": type_,
            "__num_entries__": num_entries,
            "__null_terminated__": null_terminated,
        }

        return cast("type[Array]", self._make_type(name, bases, size, alignment=type_.__alignment__, attrs=attrs))

    def _make_int_type(self, name: str, size: _int, signed: bool, *, alignment: _int | None = None) -> type[Int]:
        return cast("type[Int]", self._make_type(name, (Int,), size, alignment=alignment, attrs={"__signed__": signed}))

    def _make_packed_type(self, name: str, fmt: str, base: type, *, alignment: _int | None = None) -> type[Packed]:
        return cast(
            "type[Packed]",
            self._make_type(
                name,
                (base, Packed),
                struct.calcsize(fmt),
                alignment=alignment,
                attrs={"__fmt__": fmt, "__signed__": fmt.islower()},
            ),
        )

    def _make_enum(self, name: str, type_: type[BaseType], values: dict[str, _int]) -> type[Enum]:
        return Enum(self, name, type_, values)

    def _make_flag(self, name: str, type_: type[BaseType], values: dict[str, _int]) -> type[Flag]:
        return Flag(self, name, type_, values)

    def _make_pointer(self, target: type[BaseType]) -> type[Pointer]:
        return self._make_type(
            f"{target.__name__}*",
            (Pointer,),
            self.pointer.__size__,
            alignment=self.pointer.__alignment__,
            attrs={"__type__": target},
        )

    def _make_struct(
        self,
        name: str,
        fields: list[Field],
        *,
        align: bool = False,
        anonymous: bool = False,
        base: type[Structure] = Structure,
    ) -> type[Structure]:
        return self._make_type(
            name,
            (base,),
            None,
            attrs={
                "__members__": fields,
                "__align__": align,
                "__anonymous__": anonymous,
            },
        )

    def _make_union(
        self, name: str, fields: list[Field], *, align: bool = False, anonymous: bool = False
    ) -> type[Structure]:
        return self._make_struct(name, fields, align=align, anonymous=anonymous, base=Union)

    @property
    def typedefs(self) -> dict[str, type[BaseType]]:
        warnings.warn(
            "The 'typedefs' property is deprecated, use 'types' instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.types

    if TYPE_CHECKING:
        # ruff: noqa: PYI042
        _int: TypeAlias = int
        _float: TypeAlias = float

        # At runtime ``endian`` is a plain attribute that ``__setattr__`` normalizes, so reading it stays fast.
        # Type checkers see a property, so that setting accepts every allowed value and reading gives the
        # normalized one.
        @property
        def endian(self) -> Endianness: ...

        @endian.setter
        def endian(self, value: AllowedEndianness) -> None: ...

        # Packed comes first, so that type checkers use its __new__, which also accepts data, e.g. uint8(fh)
        class int8(Packed[_int], _int): ...

        class uint8(Packed[_int], _int): ...

        class int16(Packed[_int], _int): ...

        class uint16(Packed[_int], _int): ...

        class int32(Packed[_int], _int): ...

        class uint32(Packed[_int], _int): ...

        class int64(Packed[_int], _int): ...

        class uint64(Packed[_int], _int): ...

        class float16(Packed[_float], _float): ...

        class float(Packed[_float], _float): ...

        class double(Packed[_float], _float): ...

        class char(Char): ...

        class wchar(Wchar): ...

        class int24(Int): ...

        class uint24(Int): ...

        class int48(Int): ...

        class uint48(Int): ...

        class int128(Int): ...

        class uint128(Int): ...

        class uleb128(LEB128): ...

        class ileb128(LEB128): ...

        class void(Void): ...

        # signed char: TypeAlias = int8
        # signed char: TypeAlias = char
        short: TypeAlias = int16
        # signed short: TypeAlias = int16
        # unsigned short: TypeAlias = uint16
        int: TypeAlias = int32
        # signed int: TypeAlias = int32
        # unsigned int: TypeAlias = uint32
        long: TypeAlias = int32
        # signed long: TypeAlias = int32
        # unsigned long: TypeAlias = uint32
        # long long: TypeAlias = int64
        # signed long long: TypeAlias = int64
        # unsigned long long: TypeAlias = uint64

        u8: TypeAlias = uint8
        u16: TypeAlias = uint16
        u32: TypeAlias = uint32
        u64: TypeAlias = uint64
        u128: TypeAlias = uint128
        __u8: TypeAlias = uint8
        __u16: TypeAlias = uint16
        __u32: TypeAlias = uint32
        __u64: TypeAlias = uint64
        __u128: TypeAlias = uint128
        uchar: TypeAlias = uint8
        ushort: TypeAlias = uint16
        uint: TypeAlias = uint32
        ulong: TypeAlias = uint32

        BYTE: TypeAlias = uint8
        CHAR: TypeAlias = char
        SHORT: TypeAlias = int16
        WORD: TypeAlias = uint16
        DWORD: TypeAlias = uint32
        LONG: TypeAlias = int32
        LONG32: TypeAlias = int32
        LONG64: TypeAlias = int64
        LONGLONG: TypeAlias = int64
        QWORD: TypeAlias = uint64
        OWORD: TypeAlias = uint128
        WCHAR: TypeAlias = wchar

        UCHAR: TypeAlias = uint8
        USHORT: TypeAlias = uint16
        ULONG: TypeAlias = uint32
        ULONG64: TypeAlias = uint64
        ULONGLONG: TypeAlias = uint64

        INT: TypeAlias = int32
        INT8: TypeAlias = int8
        INT16: TypeAlias = int16
        INT32: TypeAlias = int32
        INT64: TypeAlias = int64
        INT128: TypeAlias = int128

        UINT: TypeAlias = uint32
        UINT8: TypeAlias = uint8
        UINT16: TypeAlias = uint16
        UINT32: TypeAlias = uint32
        UINT64: TypeAlias = uint64
        UINT128: TypeAlias = uint128

        __int8: TypeAlias = int8
        __int16: TypeAlias = int16
        __int32: TypeAlias = int32
        __int64: TypeAlias = int64
        __int128: TypeAlias = int128

        # unsigned __int8: TypeAlias = uint8
        # unsigned __int16: TypeAlias = uint16
        # unsigned __int32: TypeAlias = uint32
        # unsigned __int64: TypeAlias = uint64
        # unsigned __int128: TypeAlias = uint128

        wchar_t: TypeAlias = wchar

        int8_t: TypeAlias = int8
        int16_t: TypeAlias = int16
        int32_t: TypeAlias = int32
        int64_t: TypeAlias = int64
        int128_t: TypeAlias = int128

        uint8_t: TypeAlias = uint8
        uint16_t: TypeAlias = uint16
        uint32_t: TypeAlias = uint32
        uint64_t: TypeAlias = uint64
        uint128_t: TypeAlias = uint128

        _BYTE: TypeAlias = uint8
        _WORD: TypeAlias = uint16
        _DWORD: TypeAlias = uint32
        _QWORD: TypeAlias = uint64
        _OWORD: TypeAlias = uint128


# Attribute names that types and constants may never shadow: the public API and methods of the cstruct
# class itself, plus the instance attributes created in __init__.
_RESERVED_NAMES = frozenset(dir(cstruct)) | {
    "endian",
    "consts",
    "types",
    "includes",
    "pointer",
    "_anonymous_count",
}


def _rebind_class(value: Any, cls: type, cell: types.CellType) -> Any:
    """Return the attribute of a class for a copy of that class.

    A method that uses ``super()`` has a ``__class__`` cell, which holds the class that defines it. Return a copy of
    such a method with the given cell, and other values as they are.
    """
    if isinstance(value, (classmethod, staticmethod)):
        return type(value)(_rebind_class(value.__func__, cls, cell))

    if isinstance(value, property):
        accessors = (_rebind_class(func, cls, cell) for func in (value.fget, value.fset, value.fdel))
        return property(*accessors, value.__doc__)

    if isinstance(value, cached_property):
        return cached_property(_rebind_class(value.func, cls, cell))

    if not isinstance(value, types.FunctionType) or "__class__" not in value.__code__.co_freevars:
        return value

    closure = list(value.__closure__)
    index = value.__code__.co_freevars.index("__class__")
    if closure[index].cell_contents is not cls:
        # E.g. a method of another class that is assigned to an attribute
        return value
    closure[index] = cell

    func = types.FunctionType(
        value.__code__, value.__globals__, value.__name__, value.__defaults__, closure=tuple(closure)
    )
    func.__kwdefaults__ = value.__kwdefaults__
    return update_wrapper(func, value)


def ctypes(structure: type[Structure]) -> type[_ctypes.Structure]:
    """Create ctypes structures from cstruct structures."""
    fields = []
    for field in structure.__fields__:
        t = ctypes_type(field.type)
        fields.append((field._name, t))

    return type(structure.__name__, (_ctypes.Structure,), {"_fields_": fields})


def ctypes_type(type_: type[BaseType]) -> Any:
    mapping = {
        "b": _ctypes.c_int8,
        "B": _ctypes.c_uint8,
        "h": _ctypes.c_int16,
        "H": _ctypes.c_uint16,
        "i": _ctypes.c_int32,
        "I": _ctypes.c_uint32,
        "q": _ctypes.c_int64,
        "Q": _ctypes.c_uint64,
        "f": _ctypes.c_float,
        "d": _ctypes.c_double,
    }

    if issubclass(type_, Packed) and type_.__fmt__ in mapping:
        return mapping[type_.__fmt__]

    if issubclass(type_, Char):
        return _ctypes.c_char

    if issubclass(type_, Wchar):
        return _ctypes.c_wchar

    if issubclass(type_, BaseArray):
        subtype = ctypes_type(type_.__type__)
        return subtype * type_.__num_entries__

    if issubclass(type_, Pointer):
        subtype = ctypes_type(type_.__type__)
        return _ctypes.POINTER(subtype)

    if issubclass(type_, Structure):
        return ctypes(type_)

    raise NotImplementedError(f"Type not implemented: {type_.__class__.__name__}")
