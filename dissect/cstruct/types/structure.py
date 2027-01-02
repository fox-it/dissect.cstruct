from __future__ import annotations

import base64
import io
import json
import sys
import warnings
from collections import ChainMap
from collections.abc import MutableMapping
from contextlib import contextmanager
from enum import Enum
from functools import cached_property, lru_cache
from itertools import chain, repeat
from operator import attrgetter
from textwrap import dedent
from types import FunctionType
from typing import TYPE_CHECKING, Any, BinaryIO

from dissect.cstruct.exception import DefinitionError
from dissect.cstruct.expression import Expression
from dissect.cstruct.lexer import IDENTIFIER_TYPES
from dissect.cstruct.types.base import (
    _BUFFER_TYPES,
    _IMMUTABLE_TYPES,
    _WRITE_ERRORS,
    BaseArray,
    BaseType,
    MetaType,
    _is_buffer_type,
    _write_error,
)
from dissect.cstruct.types.char import Char
from dissect.cstruct.types.enum import EnumMetaType
from dissect.cstruct.types.int import Int
from dissect.cstruct.types.packed import Packed
from dissect.cstruct.types.pointer import Pointer
from dissect.cstruct.types.void import Void
from dissect.cstruct.types.wchar import Wchar
from dissect.cstruct.util import ENDIANNESS_TO_BYTEORDER_MAP, metaproperty

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator, Mapping
    from types import FunctionType

    from typing_extensions import Self

    from dissect.cstruct.cstruct import Endianness


class Field:
    """Structure field."""

    def __init__(self, name: str | None, type_: type[BaseType], bits: int | None = None, offset: int | None = None):
        self.name = name  # The name of the field, or None if anonymous
        self._name = name or type_.__name__  # The name of the field, or the type name if anonymous
        self.type = type_
        self.bits = bits
        self.offset = offset
        # The offset of the first bit of a bit field within its storage unit
        # A bit field with a bit offset of 0 starts a new storage unit
        self.bit_offset = 0
        self.alignment = type_.__alignment__ or 1

    @cached_property
    def bits_type(self) -> type[Int | Packed]:
        """The integer type that the bits of a bit field are read and written as, e.g. ``uint8`` for ``char c : 4``.

        Raises a :class:`DefinitionError` for a type that can't be a bit field, e.g. ``float f : 4``.
        """
        type_ = self.type
        if isinstance(type_, EnumMetaType):
            type_ = type_.__type__
        if issubclass(type_, Char):
            return type_.__cs__.uint8
        if issubclass(type_, Wchar):
            return type_.__cs__.uint16
        # E.g. float, uleb128 or a pointer
        if not (issubclass(type_, (Int, Packed)) and issubclass(type_, int)):
            raise DefinitionError(f"Bit fields of type {type_.__name__} are unsupported")
        return type_

    @property
    def is_unnamed_bits(self) -> bool:
        """Whether this is an unnamed bit field, e.g. ``uint8 : 4``, which takes up bits but has no value."""
        return self.name is None and self.bits is not None

    def __repr__(self) -> str:
        bits_str = f" : {self.bits}" if self.bits else ""
        return f"<Field {self.name} {self.type.__name__}{bits_str}>"


class StructureMetaType(MetaType):
    """Base metaclass for cstruct structure type classes."""

    __members__: dict[str, Field]
    """Mapping of field names to :class:`Field` objects, including "folded" fields from anonymous structures."""
    __lookup__: dict[str, Field]
    """Mapping of "raw" field names to :class:`Field` objects. E.g. holds the anonymous struct and not its fields."""
    __fields__: list[Field]
    """List of :class:`Field` objects for this structure. This is the structures' Single Source Of Truth."""

    # Internal
    __align__: bool
    __packed__ = False  # Whether the fields are not aligned, even if __align__ is set
    __anonymous__: bool
    __updating__ = False
    __compiled__ = False
    __static_sizes__: dict[str, int]  # Cache of static sizes by field name

    def __new__(metacls, name: str, bases: tuple[type, ...], classdict: dict[str, Any], **kwargs) -> Self:  # type: ignore
        if (fields := classdict.pop("__members__", None)) is not None:
            metacls._update_fields(metacls, fields, align=classdict.get("__align__", False), classdict=classdict)

        cls = super().__new__(metacls, name, bases, classdict, **kwargs)
        if fields is None and not any(
            cls.__init__ is base.__init__ and cls.__new__ is base.__new__
            for base in bases
            if isinstance(base, StructureMetaType)
        ):
            # Read with type.__call__, so that the __init__ or __new__ of the subclass or another parent is called
            cls.__construct__ = None
        return cls

    def __call__(cls, /, *args, **kwargs) -> Self:  # type: ignore
        if len(args) == 1 and not kwargs:
            # Fast paths for the most common cases
            obj = args[0]
            if type(obj) in _BUFFER_TYPES:
                return cls._read(io.BytesIO(obj), endian=cls.__cs__.endian)

            if hasattr(obj, "read") and not isinstance(obj, cls):
                return cls._read(obj, endian=cls.__cs__.endian)

        if not args and not kwargs:
            obj = type.__call__(cls)
            object.__setattr__(obj, "__dynamic_sizes__", {})
            return obj

        return super().__call__(*args, **kwargs)

    def _normalize(cls, value: Any) -> Any:
        if isinstance(value, (Structure, UnionProxy)):
            # E.g. a structure of another type with the same fields
            return value
        return super()._normalize(value)

    def _update_fields(
        cls, fields: list[Field], align: bool = False, classdict: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        classdict = classdict or {}

        lookup = {}
        raw_lookup = {}
        field_names = []
        static_sizes = {}
        for field in fields:
            if cls.__packed__:
                field.alignment = 1

            if field._name in lookup and field._name != "_" and not field.is_unnamed_bits:
                raise DefinitionError(f"Duplicate field name: {field._name}")

            if field.bits is not None and field.bits <= 0:
                raise DefinitionError(f"Width of bit field {field._name} is zero or negative")

            if field.bits and field.bits > field.bits_type.__size__ * 8:
                raise DefinitionError(f"Width of bit field {field._name} exceeds its type")

            # Only part of the layout, so it's not a member, an argument of __init__ or part of __eq__
            if field.is_unnamed_bits:
                continue

            if not field.type.__dynamic__:
                static_sizes[field._name] = field.type.__size__

            if isinstance(field.type, StructureMetaType) and field.name is None:
                for anon_field in field.type.__members__.values():
                    attr = f"{field._name}.{anon_field.name}"
                    classdict[anon_field.name] = property(attrgetter(attr), attrsetter(attr))

                lookup.update(field.type.__members__)
            else:
                lookup[field._name] = field

            raw_lookup[field._name] = field

        field_names = lookup.keys()
        classdict["__members__"] = lookup
        classdict["__lookup__"] = raw_lookup
        classdict["__fields__"] = fields
        classdict["__static_sizes__"] = static_sizes
        classdict["__bool__"] = _generate__bool__(field_names)

        if issubclass(cls, UnionMetaType) or isinstance(cls, UnionMetaType):
            classdict["__write_field__"] = _write_field(raw_lookup.values())
            classdict["__construct__"] = object.__new__
            classdict["__init__"] = _generate_union__init__(raw_lookup.values())
            # Not a great way to do this but it works for now
            classdict["__eq__"] = Union.__eq__
        else:
            classdict["__init__"] = _generate_structure__init__(raw_lookup.values())
            classdict["__construct__"] = _generate_structure__construct__(raw_lookup.keys())
            classdict["__eq__"] = _generate__eq__(field_names)

        classdict["__hash__"] = _generate__hash__(field_names)

        # If we're calling this as a class method or a function on the metaclass
        if issubclass(cls, type):
            size, alignment = cls._calculate_size_and_offsets(cls, fields, align, classdict.get("__alignment__") or 0)
        else:
            size, alignment = cls._calculate_size_and_offsets(fields, align, cls.__alignment__ or 0)

        classdict["__size__"] = size
        classdict["__alignment__"] = alignment
        classdict["__dynamic__"] = size is None

        return classdict

    def _calculate_size_and_offsets(cls, fields: list[Field], align: bool, alignment: int) -> tuple[int | None, int]:
        """Iterate all fields in this structure to calculate the field offsets and total structure size.

        If a structure has a dynamic field, further field offsets will be set to None and ``self.__dynamic__``
        will be set to ``True``.

        ``alignment`` is the minimum alignment of the structure, e.g. 8 for ``__attribute__((aligned(8)))``.
        """
        # The current offset, set to None if we become dynamic
        offset = 0

        # The type of the current storage unit of bit fields
        bits_type = None
        # How many bits we have left in the current storage unit
        bits_remaining = 0

        for field in fields:
            if field.offset is not None:
                # If a field already has an offset, it's leading
                offset = field.offset

            # Bit fields have special logic, modelled after MSVC. A bit field shares the current storage unit...
            shares_bits = (
                field.bits
                # ... if there is one
                and bits_type is not None
                # ... of the same size, e.g. not for uint16 f1 : 8, uint32 f2 : 8;
                and field.bits_type.__size__ == bits_type.__size__
                # ... with enough bits left, e.g. not for uint8 f1 : 4, uint8 f2 : 6;
                and field.bits <= bits_remaining
                # ... and it doesn't have its own offset
                and field.offset is None
            )

            # A bit field that shares a storage unit is already aligned
            if align and offset is not None and not shares_bits:
                # Round to next alignment
                offset += -offset & (field.alignment - 1)

            # The alignment of this struct is equal to its largest members' alignment
            alignment = max(alignment, field.alignment)

            if field.bits:
                if not shares_bits:
                    # Start a new storage unit
                    bits_type = field.bits_type
                    bits_remaining = bits_type.__size__ * 8
                    field.offset = offset

                    if offset is not None:
                        # We're not dynamic, update the structure size and current offset
                        offset += bits_type.__size__

                field.bit_offset = bits_type.__size__ * 8 - bits_remaining
                bits_remaining -= field.bits
            else:
                # Reset bits stuff
                bits_type = None
                bits_remaining = 0

                field.offset = offset

                if offset is not None:
                    # We're not dynamic, update the structure size and current offset
                    try:
                        field_len = len(field.type)
                    except TypeError:
                        # This field is dynamic
                        offset = None
                        continue

                    offset += field_len

        if align and offset is not None:
            # Add "tail padding" if we need to align
            # This bit magic rounds up to the next alignment boundary
            # E.g. offset = 3; alignment = 8; -offset & (alignment - 1) = 5
            offset += -offset & (alignment - 1)

        # The structure size is whatever the currently calculated offset is
        return offset, alignment

    def _read(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> Self:  # type: ignore
        struct_start = stream.tell()

        result = {}
        sizes = {}
        for field in cls.__fields__:
            offset = stream.tell()

            if (field_offset := field.offset) is not None and offset != struct_start + field_offset:
                # Field is at a specific offset, either aligned or added that way
                offset = struct_start + field_offset
                stream.seek(offset)

            # A bit field that shares a storage unit is already aligned
            if cls.__align__ and field_offset is None and not (field.bits and field.bit_offset):
                # Previous field was dynamically sized and we need to align
                offset += (struct_start - offset) & (field.alignment - 1)
                stream.seek(offset)

            if field.bits:
                bits_type = field.bits_type
                if not field.bit_offset:
                    unit = bits_type._read(stream, endian=endian)
                    little = ENDIANNESS_TO_BYTEORDER_MAP[endian] == "little"

                if field.is_unnamed_bits:
                    continue

                value = _get_bits(unit, bits_type, field.bit_offset, field.bits, little)
                # Values are of the integer type of the bit field, e.g. a uint8 for char c : 4
                value = field.type(value) if isinstance(field.type, EnumMetaType) else type.__call__(bits_type, value)

                result[field._name] = value
                continue

            value = field.type._read(stream, context=result, endian=endian)

            result[field._name] = value
            if field.type.__dynamic__:
                sizes[field._name] = stream.tell() - offset

        if cls.__align__:
            # Add the tail padding
            stream.seek((struct_start - stream.tell()) & (cls.__alignment__ - 1), io.SEEK_CUR)

        if (construct := cls.__construct__) is not None:
            # This bypasses the __init__ method
            obj = construct(cls, *result.values())
        else:
            # Using type.__call__ directly calls the __init__ method of the class
            # This is faster than calling cls() and bypasses the metaclass __call__ method
            obj = type.__call__(cls, **result)
        obj.__dynamic_sizes__ = sizes
        return obj

    def _read_0(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> list[Self]:  # type: ignore
        result = []

        while obj := cls._read(stream, context=context, endian=endian):
            result.append(obj)

        return result

    def _write(cls, stream: BinaryIO, data: Structure, *, endian: Endianness) -> int:
        # The type of the storage unit of the bit fields that are being written, and its value
        unit_type = None
        unit = 0
        struct_start = stream.tell()
        lookup = cls.__lookup__

        for field in cls.__fields__:
            field_type = field.bits_type if field.bits else field.type
            shares_unit = field.bits and field.bit_offset

            # The storage unit is written before the first field that doesn't share it, e.g. f2 of
            # uint16 f1 : 8, uint32 f2 : 8;
            if unit_type is not None and not shares_unit:
                _write_unit(stream, unit_type, unit, endian)
                unit_type = None

            offset = stream.tell()

            if field.offset is not None and offset < struct_start + field.offset:
                # Field is at a specific offset, either aligned or added that way
                stream.write(b"\x00" * (struct_start + field.offset - offset))
                offset = struct_start + field.offset

            # A bit field that shares a storage unit is already aligned
            if cls.__align__ and field.offset is None and not shares_unit:
                # Previous field was dynamically sized and we need to align
                align_pad = (struct_start - offset) & (field.alignment - 1)
                stream.write(b"\x00" * align_pad)
                offset += align_pad

            value = getattr(data, field._name) if lookup.get(field._name) is field or field.type.__dynamic__ else None
            if value is None:
                value = field_type.__default__()

            try:
                if field.bits:
                    if not shares_unit:
                        unit_type = field_type
                        unit = 0
                        little = ENDIANNESS_TO_BYTEORDER_MAP[endian] == "little"

                    # Enum members and plain integers are shifted into the storage unit the same way
                    unit |= _set_bits(value, field_type, field.bit_offset, field.bits, little)
                else:
                    field_type._write(stream, value, endian=endian)
            except _WRITE_ERRORS as e:
                # Prefix the field names that lead to the value that can't be written, e.g. ``.size`` to
                # ``.header.size``, but not with an anonymous structure, as its fields are part of this structure
                name = f".{field.name}" if field.name else ""
                e._cstruct_breadcrumbs = name + getattr(e, "_cstruct_breadcrumbs", "")
                raise

        if unit_type is not None:
            _write_unit(stream, unit_type, unit, endian)

        if cls.__align__:
            # Add the tail padding
            stream.write(b"\x00" * ((struct_start - stream.tell()) & (cls.__alignment__ - 1)))

        return stream.tell() - struct_start

    def add_field(cls, name: str, type_: type[BaseType], bits: int | None = None, offset: int | None = None) -> None:
        field = Field(name, type_, bits=bits, offset=offset)
        cls.__fields__.append(field)

        if not cls.__updating__:
            cls.commit()

    @contextmanager
    def start_update(cls) -> Generator[None]:
        try:
            cls.__updating__ = True
            yield
        finally:
            cls.commit()
            cls.__updating__ = False

    def commit(cls) -> None:
        cls._set_attributes(cls._update_fields(cls.__fields__, cls.__align__))

        if cls.__compiled__:
            # If the previous class was compiled try to compile this too
            from dissect.cstruct import compiler

            compiler.compile_structure(cls)

    def _set_attributes(cls, attrs: dict[str, Any]) -> None:
        for key, value in attrs.items():
            setattr(cls, key, value)

    def cdef(cls, *, recursive: bool = False) -> str:
        """Render this structure (or union) back to its C-style definition.

        When ``recursive=True``, any ``#define`` constants referenced in array sizes are emitted as well, so that the
        result can be parsed on its own. Note that the result is semantically equivalent to the original definition,
        but not necessarily identical.

        Args:
            recursive: Also emit the definitions of any types referenced by this structure.

        Returns:
            The C-style definition as a string.
        """

        def _deps(type_: MetaType, seen: set[MetaType | str]) -> list[MetaType | str]:
            base, _, dimensions = _decompose_type(type_)

            deps = []
            for dim in dimensions:
                if isinstance(dim, Expression):
                    for token in dim._tokens:
                        if (
                            token.type in IDENTIFIER_TYPES
                            and token.value in cls.__cs__.consts
                            and token.value not in seen
                        ):
                            deps.append(token.value)
                            seen.add(token.value)

            if base in seen:
                return deps
            seen.add(base)

            if isinstance(base, StructureMetaType):
                for field in base.__fields__:
                    deps.extend(_deps(field.type, seen))
            elif issubclass(base, BaseArray):
                deps.extend(_deps(base, seen))
            elif not isinstance(base, EnumMetaType):
                return deps

            # Anonymous types are not emitted, but their dependencies are
            if base is cls or not _is_anonymous(base):
                deps.append(base)

            return deps

        consts = []
        blocks = []
        for type_ in _deps(cls, set()) if recursive else [cls]:
            if isinstance(type_, str):
                consts.append(_render_define(type_, cls.__cs__.consts[type_]))
            else:
                blocks.append(_render_definition(type_, _type_name(type_)))

        return ("\n".join(consts) + "\n\n" if consts else "") + ("\n\n".join(blocks) if blocks else "")

    @metaproperty
    def fields(cls) -> dict[str, Field]:
        """List of :class:`Field` objects for this structure."""
        warnings.warn(
            "The 'fields' property is deprecated, use '__members__' instead.",
            DeprecationWarning,
            stacklevel=3,
        )
        return cls.__members__

    @metaproperty
    def lookup(cls) -> dict[str, Field]:
        """Mapping of "raw" field names to :class:`Field` objects."""
        warnings.warn(
            "The 'lookup' property is deprecated, use '__lookup__' instead.",
            DeprecationWarning,
            stacklevel=3,
        )
        return cls.__lookup__


class Structure(BaseType, metaclass=StructureMetaType):
    """Base class for cstruct structure type classes.

    Note that setting attributes which do not correspond to a field in the structure results in undefined behavior.
    For performance reasons, the structure does not check if the field exists when writing to an attribute. It also
    does not convert the value to the type of the field, unlike the values that are given on initialization.
    """

    __dynamic_sizes__: dict[str, int]

    __construct__: Callable[..., Self] | None = None
    """Creates an instance without calling ``__init__``, or ``None`` if a class has its own ``__init__`` or ``__new__``.

    For a structure, the arguments are the values of all fields.
    """

    def __len__(self) -> int:
        if self.__class__.__size__ is not None:
            return self.__class__.__size__
        return MetaType.write(self.__class__, io.BytesIO(), self)

    def __bytes__(self) -> bytes:
        return MetaType.dumps(self.__class__, self)

    if sys.version_info >= (3, 12):
        # The buffer protocol of Python classes, so that e.g. ``fh.write(obj)`` works, needs Python 3.12 or newer.
        # It gives the same bytes as ``bytes(obj)``.
        def __buffer__(self, flags: int) -> memoryview:
            return memoryview(bytes(self))

    def __getitem__(self, item: str) -> Any:
        return getattr(self, item)

    def __repr__(self) -> str:
        values = []
        for name, field in self.__class__.__members__.items():
            value = self[name]
            if issubclass(field.type, int) and not issubclass(field.type, (Pointer, Enum)):
                value = hex(value)
            else:
                value = repr(value)
            values.append(f"{name}={value}")

        return f"<{self.__class__.__name__} {' '.join(values)}>"

    @property
    def __values__(self) -> MutableMapping[str, Any]:
        return StructureValuesProxy(self)

    @property
    def __sizes__(self) -> Mapping[str, int | None]:
        # Structures created from values instead of parsed have no dynamic sizes
        return ChainMap(self.__class__.__static_sizes__, getattr(self, "__dynamic_sizes__", {}))


class StructureValuesProxy(MutableMapping):
    """A proxy for the values of fields of a Structure."""

    def __init__(self, struct: Structure):
        self._struct: Structure = struct

    def __getitem__(self, key: str) -> Any:
        if key in self:
            return getattr(self._struct, key)
        raise KeyError(key)

    def __setitem__(self, key: str, value: Any) -> None:
        if key in self:
            return setattr(self._struct, key, value)
        raise KeyError(key)

    def __contains__(self, key: str) -> bool:
        return key in self._struct.__class__.__members__

    def __iter__(self) -> Iterator[str]:
        return iter(self._struct.__class__.__members__)

    def __len__(self) -> int:
        return len(self._struct.__class__.__members__)

    def __repr__(self) -> str:
        return repr(dict(self))

    def __delitem__(self, _: str):
        # Is abstract in base, but deleting is not supported.
        raise NotImplementedError("Cannot delete fields from a Structure")


class UnionMetaType(StructureMetaType):
    """Base metaclass for cstruct union type classes."""

    __write_field__: Field | None
    """The field that this union is written by."""

    def __call__(cls, /, *args, **kwargs) -> Self:  # type: ignore
        obj: Union = super().__call__(*args, **kwargs)

        if not hasattr(obj, "__buf__"):
            # If we don't have a __buf__ attribute, we haven't read from a stream and are initializing with values
            # Set default internal attributes
            object.__setattr__(obj, "__buf__", None)
            object.__setattr__(obj, "__endian__", cls.__cs__.endian)

        # Calling with non-stream args or kwargs means we are initializing with values
        if (args and not (len(args) == 1 and (hasattr(args[0], "read") or _is_buffer_type(args[0])))) or kwargs:
            # We don't support user initialization of dynamic unions yet
            if cls.__dynamic__:
                raise NotImplementedError("Initializing a dynamic union is not yet supported")

            # User (partial) initialization, rebuild the union
            # First user-provided field is the one used to rebuild the union
            fields = (field for field in cls.__fields__ if not field.is_unnamed_bits)
            arg_fields = (field._name for _, field in zip(args, fields, strict=False))
            kwarg_fields = (name for name in kwargs if name in cls.__lookup__)
            if (first_field := next(chain(arg_fields, kwarg_fields), None)) is not None:
                obj._rebuild(first_field)
        elif not args and not kwargs:
            # Initialized with default values
            # Note that we proxify here in case we have a default initialization (cls())
            # We don't proxify in case we read from a stream, as we do that later on in _read at a more appropriate time
            # Same with (partial) user initialization, we do that after rebuilding the union
            obj._proxify()

        return obj

    def _calculate_size_and_offsets(cls, fields: list[Field], align: bool, alignment: int) -> tuple[int | None, int]:
        size = 0

        for field in fields:
            if size is not None:
                try:
                    size = max(len(field.type), size)
                except TypeError:
                    size = None

            alignment = max(field.alignment, alignment)

        if align and size is not None:
            # Add "tail padding" if we need to align
            # This bit magic rounds up to the next alignment boundary
            # E.g. offset = 3; alignment = 8; -offset & (alignment - 1) = 5
            size += -size & (alignment - 1)

        return size, alignment

    def _read_fields(
        cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness
    ) -> tuple[dict[str, Any], dict[str, int]]:
        result = {}
        sizes = {}

        if cls.__size__ is None:
            offset = stream.tell()
            buf = stream
        else:
            offset = 0
            buf = io.BytesIO(stream.read(cls.__size__))

        for field in cls.__fields__:
            if field.is_unnamed_bits:
                continue

            field_type = field.type

            start = 0
            if field.offset is not None:
                start = field.offset

            buf.seek(offset + start)
            if field.bits:
                # Every bit field of a union starts at the first bit of its storage unit
                bits_type = field.bits_type
                unit = bits_type._read(buf, endian=endian)
                value = _get_bits(unit, bits_type, 0, field.bits, ENDIANNESS_TO_BYTEORDER_MAP[endian] == "little")
                value = field_type(value) if isinstance(field_type, EnumMetaType) else type.__call__(bits_type, value)
            else:
                value = field_type._read(buf, context=result, endian=endian)

            result[field._name] = value
            if field.type.__dynamic__:
                sizes[field._name] = buf.tell() - start

        return result, sizes

    def _read(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> Self:  # type: ignore
        if cls.__size__ is None:
            start = stream.tell()
            result, sizes = cls._read_fields(stream, context=context, endian=endian)
            size = stream.tell() - start
            stream.seek(start)
            buf = stream.read(size)
        elif _uses_generated_init(cls):
            # Fast path for static unions
            buf = stream.read(cls.__size__)
            result, sizes = cls._read_fields(io.BytesIO(buf), endian=endian)

            obj: Union = object.__new__(cls)
            obj.__dict__.update(result)
            object.__setattr__(obj, "__dynamic_sizes__", sizes)
            object.__setattr__(obj, "__buf__", buf)
            object.__setattr__(obj, "__endian__", endian)
            obj._proxify()
            return obj
        else:
            result = {}
            sizes = {}
            buf = stream.read(cls.__size__)

        # Create the object and set the values
        # Using type.__call__ directly calls the __init__ method of the class
        # This is faster than calling cls() and bypasses the metaclass __call__ method
        # It also makes it easier to differentiate between user-initialization of the class
        # and initialization from a stream read
        obj: Union = type.__call__(cls, **result)
        object.__setattr__(obj, "__dynamic_sizes__", sizes)
        object.__setattr__(obj, "__buf__", buf)
        object.__setattr__(obj, "__endian__", endian)

        if cls.__size__ is not None:
            obj._update()

        # Proxify any nested structures
        obj._proxify()

        return obj

    def _write(cls, stream: BinaryIO, data: Union, *, endian: Endianness) -> int:
        if cls.__dynamic__:
            raise NotImplementedError("Writing dynamic unions is not yet supported")

        offset = stream.tell()
        expected_offset = offset + len(cls)

        if (field := cls.__write_field__) is not None:
            value = getattr(data, field._name)
            if field.bits:
                _write_union_bits(stream, field, value, data.__buf__ or bytes(len(cls)), data.__endian__, endian)
            else:
                field.type._write(stream, value, endian=endian)

        # If we haven't filled the union size yet, pad it
        if remaining := expected_offset - stream.tell():
            stream.write(b"\x00" * remaining)

        return stream.tell() - offset


class Union(Structure, metaclass=UnionMetaType):
    """Base class for cstruct union type classes."""

    __buf__: bytes
    __endian__: Endianness

    def __eq__(self, other: object) -> bool:
        return self.__class__ is other.__class__ and bytes(self) == bytes(other)

    def __setattr__(self, attr: str, value: Any) -> None:
        if self.__class__.__dynamic__:
            raise NotImplementedError("Modifying a dynamic union is not yet supported")

        super().__setattr__(attr, value)
        # Fields of an anonymous structure are rebuilt through the proxy of that structure
        if attr in self.__class__.__lookup__:
            self._rebuild(attr)

    def _rebuild(self, attr: str) -> None:
        if (cur_buf := getattr(self, "__buf__", None)) is None:
            cur_buf = b"\x00" * self.__class__.__size__

        buf = io.BytesIO(cur_buf)
        field = self.__class__.__lookup__[attr]
        offset = field.offset or 0
        buf.seek(offset)

        field_type = field.bits_type if field.bits else field.type
        if (value := getattr(self, attr)) is None:
            value = field_type.__default__()

        # The bytes stay as they were if writing fails
        new_buf = cur_buf
        try:
            if field.bits:
                _write_union_bits(buf, field, value, cur_buf[offset:], self.__endian__, self.__endian__)
            else:
                field_type._write(buf, value, endian=self.__endian__)
            new_buf = buf.getvalue()
        except DefinitionError:
            raise
        except _WRITE_ERRORS as e:
            # E.g. `u.y` for y of an anonymous structure, not `u.__anonymous_0__.y`
            name = f".{field.name}" if field.name else ""
            e._cstruct_breadcrumbs = name + getattr(e, "_cstruct_breadcrumbs", "")
            raise _write_error(self.__class__, e) from e
        finally:
            # The fields are read back from the bytes also if writing fails, e.g. b stays 0 after u.b = 300
            object.__setattr__(self, "__buf__", new_buf)
            self._update()

            # (Re-)proxify all values
            self._proxify()

    def _update(self) -> None:
        result, sizes = self.__class__._read_fields(io.BytesIO(self.__buf__), endian=self.__endian__)
        self.__dict__.update(result)
        object.__setattr__(self, "__dynamic_sizes__", sizes)

    def _proxify(self) -> None:
        def _proxy_structure(value: Structure, attr: str | None = None) -> None:
            for field in value.__class__.__fields__:
                if issubclass(field.type, Structure):
                    nested_value = getattr(value, field._name)
                    # Changing a nested field rebuilds the union from the top level field it's in
                    member = attr or field._name
                    object.__setattr__(value, field._name, UnionProxy(self, member, nested_value))
                    # The value of a nested union is already a proxy for each union it's in, so continue with the value
                    # behind them
                    while isinstance(nested_value, UnionProxy):
                        nested_value = nested_value.__target__
                    _proxy_structure(nested_value, member)

        _proxy_structure(self)


class UnionProxy:
    __union__: Union
    __attr__: str
    __target__: Structure

    def __init__(self, union: Union, attr: str, target: Structure):
        object.__setattr__(self, "__union__", union)
        object.__setattr__(self, "__attr__", attr)
        object.__setattr__(self, "__target__", target)

    def __len__(self) -> int:
        return len(self.__target__)

    def __bytes__(self) -> bytes:
        return bytes(self.__target__)

    if sys.version_info >= (3, 12):
        # The buffer protocol of Python classes, so that e.g. ``fh.write(obj)`` works, needs Python 3.12 or newer.
        # It gives the same bytes as ``bytes(obj)``.
        def __buffer__(self, flags: int) -> memoryview:
            return memoryview(bytes(self))

    def __getitem__(self, item: str) -> Any:
        return getattr(self.__target__, item)

    def __repr__(self) -> str:
        return repr(self.__target__)

    def __getattr__(self, attr: str) -> Any:
        return getattr(self.__target__, attr)

    def __setattr__(self, attr: str, value: Any) -> None:
        setattr(self.__target__, attr, value)
        self.__union__._rebuild(self.__attr__)


def asdict(obj: Structure | UnionProxy) -> dict[str, Any]:
    """Return the field values of a structure or union as a dict, like :func:`dataclasses.asdict`.

    The keys are the field names in :attr:`StructureMetaType.__members__`, so the fields of anonymous structures and
    unions are part of the parent, and a union has all of its fields. Nested structures and unions become dicts and
    arrays become lists. Other values are returned as they are: enum members stay enum members, and pointers are not
    dereferenced.

    Note that this is different from :func:`dumpstruct` called with ``output="dict"``: this function returns a
    dictionary with pairs of field names and values, rather than a dictionary that describes the layout of the
    structure (hex bytes, offsets, display strings).

    Args:
        obj: The structure or union to convert.

    Raises:
        TypeError: If ``obj`` is not a structure or union instance.
    """
    while isinstance(obj, UnionProxy):
        obj = obj.__target__

    if not isinstance(obj, Structure):
        raise TypeError("asdict() should be called on Structure instances")

    return _asdict_value(obj)


def _asdict_value(value: Any) -> Any:
    # Structures in a union are proxied
    while isinstance(value, UnionProxy):
        value = value.__target__

    if isinstance(value, Structure):
        return {name: _asdict_value(getattr(value, name)) for name in value.__class__.__members__}

    if isinstance(value, (list, tuple)):
        # The entries of an array of other types are returned as they are, copying them is much faster
        if isinstance(value, BaseArray) and not issubclass(value.__type__, (Structure, BaseArray)):
            return list(value)
        return [_asdict_value(item) for item in value]

    return value


class JSONEncoder(json.JSONEncoder):
    """JSON encoder for structures and unions, and the values of their fields.

    Structures and unions are encoded as objects with the fields of :func:`asdict`. Bytes, such as the values of
    ``char`` arrays, are encoded as base64 strings and ``void`` values as ``null``. Enum and flag members and pointers
    are integers, which :mod:`json` encodes as numbers.

    Example:
        >>> json.dumps({"header": header}, cls=JSONEncoder)
    """

    def default(self, o: Any) -> Any:
        if isinstance(o, (Structure, UnionProxy)):
            return asdict(o)

        if isinstance(o, _BUFFER_TYPES):
            return base64.b64encode(o).decode()

        if isinstance(o, Void):
            return None

        return super().default(o)


def asjson(obj: Structure | UnionProxy, **kwargs) -> str:
    """Return the field values of a structure or union as a JSON string, encoded with :class:`JSONEncoder`.

    Note that this is different from :func:`dumpstruct` called with ``output="json"``: this function returns a
    JSON string with pairs of field names and values, rather than a JSON string that describes the layout of the
    structure (hex bytes, offsets, display strings).

    Args:
        obj: The structure or union to convert.
        **kwargs: Keyword arguments for :func:`json.dumps`, e.g. ``indent``.

    Raises:
        TypeError: If ``obj`` is not a structure or union instance.
    """
    return json.dumps(asdict(obj), cls=JSONEncoder, **kwargs)


def _decompose_type(type_: MetaType) -> tuple[MetaType, int, list[int | Expression | None]]:
    """Return the base type, the amount of pointers and the array dimensions of the declaration of a type."""
    dimensions = []
    while issubclass(type_, BaseArray):
        dimensions.append(type_.__num_entries__)
        type_ = type_.__type__

    stars = 0
    while issubclass(type_, Pointer):
        stars += 1
        type_ = type_.__type__

    return type_, stars, dimensions


def _render_define(name: str, value: Any) -> str:
    """Render a constant as a ``#define``."""
    # The members of an anonymous enum are constants too, e.g. X of enum { X = 1 }; is 1
    return f"#define {name} {value.value if isinstance(value, Enum) else value!r}"


def _render_definition(type_: MetaType, name: str, known: set[MetaType] | None = None) -> str:
    """Render the definition of a type with the given name, or a typedef if that's not the name of the type itself.

    See :func:`_render_declaration` for ``known``.
    """
    if type_.__name__ == name:
        return "\n".join(_render_body(type_, known)) + ";"
    return f"typedef {_render_declaration(type_, name, known)};"


def _render_body(type_: StructureMetaType | EnumMetaType, known: set[MetaType] | None) -> list[str]:
    """Render a structure, union, enum or flag, without the semicolon."""
    if known is not None:
        known.add(type_)

    if isinstance(type_, EnumMetaType):
        return type_.cdef()[:-1].split("\n")

    keyword = "union" if isinstance(type_, UnionMetaType) else "struct"
    title = keyword if type_.__anonymous__ else f"{keyword} {type_.__name__}"

    lines = [f"{title} {{"]
    for field in type_.__fields__:
        declaration = _render_declaration(field.type, field.name or "", known)
        if field.bits is not None:
            declaration = f"{declaration} : {field.bits}"
        lines.extend(f"    {line}" for line in f"{declaration};".split("\n"))

    attributes = ["packed"] if type_.__packed__ else []
    if type_.__alignment__ > max((field.alignment for field in type_.__fields__), default=0):
        attributes.append(f"aligned({type_.__alignment__})")

    lines.append(f"}} __attribute__(({', '.join(attributes)}))" if attributes else "}")
    return lines


def _render_declaration(type_: MetaType, name: str, known: set[MetaType] | None) -> str:
    """Render the declaration of a field or typedef, e.g. ``uint8 *name[4]``.

    The full definition of a type is part of the declaration if the type is anonymous or not in ``known``, e.g.
    ``struct inner { ... } name``. If ``known`` is ``None``, all types with a name are known.
    """
    base, stars, dimensions = _decompose_type(type_)

    declarator = "*" * stars + name + "".join(f"[{'' if dim is None else dim}]" for dim in dimensions)

    if isinstance(base, (StructureMetaType, EnumMetaType)) and (
        _is_anonymous(base) or (known is not None and base not in known)
    ):
        result = "\n".join(_render_body(base, known))
    else:
        result = _type_name(base)

    return f"{result} {declarator}" if declarator else result


def _is_anonymous(type_: MetaType) -> bool:
    """Return whether a type has no name in a definition, e.g. ``struct { ... } field;``."""
    if issubclass(type_, BaseArray):
        return _type_name(type_) == type_.__name__
    return type_.__anonymous__ if isinstance(type_, StructureMetaType) else not type_.__name__


def _type_name(type_: MetaType) -> str:
    """Return the name of a type in a definition."""
    if issubclass(type_, BaseArray):
        # The type of a pointer to an array, which only has a name in C if there's a typedef, e.g. typedef uint8 K[4];
        return next((name for name, other in type_.__cs__.types.items() if other is type_), type_.__name__)
    return type_.__name__


def attrsetter(path: str) -> Callable[[Any], Any]:
    path, _, attr = path.rpartition(".")
    path = path.split(".")

    def _func(obj: Any, value: Any) -> Any:
        for name in path:
            obj = getattr(obj, name)
        setattr(obj, attr, value)

    return _func


def _uses_generated_init(type_: type[Structure]) -> bool:
    """Return whether a structure type uses a generated ``__init__``, so we can bypass it by setting attributes.

    The generated ``__init__`` is set together with ``__fields__``, so a subclass with only its own ``__init__``
    doesn't count.
    """
    return "__fields__" in type_.__dict__ and type_.__construct__ is not None and type_.__new__ is object.__new__


def _is_discarded(type_: type[Structure], field: Field) -> bool:
    """Return whether a field is written as null bytes, e.g. the first one of ``uint8 _; uint8 _;``.

    A structure only keeps the value of the last field with a name. A dynamic field doesn't have a size to write.
    """
    if field.is_unnamed_bits:
        return True
    return type_.__lookup__.get(field._name, field) is not field and not field.type.__dynamic__


def _codegen(func: FunctionType) -> FunctionType:
    """Decorator that generates a template function with a specified number of fields.

    This code is a little complex but allows use to cache generated functions for a specific number of fields.
    For example, if we generate a structure with 10 fields, we can cache the generated code for that structure.
    We can then reuse that code and patch it with the correct field names when we create a new structure with 10 fields.

    The functions that are decorated with this decorator should take a list of field names and return a string of code.
    The decorated function is needs to be called with the number of fields, instead of the field names.
    The confusing part is that that the original function takes field names, but you then call it with
    the number of fields instead.

    Inspired by https://github.com/dabeaz/dataklasses.

    Args:
        func: The decorated function that takes a list of field names and returns a string of code.

    Returns:
        A cached function that generates the desired function code, to be called with the number of fields.
    """

    def make_func_code(num_fields: int) -> FunctionType:
        exec(func([f"_{n}" for n in range(num_fields)]), {}, d := {})
        return d.popitem()[1]

    make_func_code.__wrapped__ = func
    return lru_cache(make_func_code)


@_codegen
def _make_structure__init__(fields: list[str]) -> str:
    """Generates an ``__init__`` method for a structure with the specified fields.

    Args:
        fields: List of field names.
    """
    field_args = ", ".join(f"{field} = None" for field in fields)
    # Fast path for values that already have the type of the field
    field_init = "\n".join(
        f" self.{name} = _{i}_default() if {name} is None"
        f" else {name} if type({name}) is _{i}_type else _{i}_normalize({name})"
        for i, name in enumerate(fields)
    )

    code = f"def __init__(self, /{', ' + field_args or ''}):\n"
    return code + (field_init or " pass")


@_codegen
def _make_structure__construct__(fields: list[str]) -> str:
    """Generates a ``__construct__`` function for a structure with the specified fields.

    Args:
        fields: List of field names.
    """
    field_args = "".join(f", {field}" for field in fields)
    field_init = "".join(f" self.{name} = {name}\n" for name in fields)

    code = f"def __construct__(cls{field_args}):\n self = object.__new__(cls)\n"
    return code + field_init + " return self"


@_codegen
def _make_union__init__(fields: list[str]) -> str:
    """Generates an ``__init__`` method for a class with the specified fields using setattr.

    Args:
        fields: List of field names.
    """
    field_args = ", ".join(f"{field} = None" for field in fields)
    field_init = "\n".join(
        f" object.__setattr__(self, '{name}', _{i}_default() if {name} is None"
        f" else {name} if type({name}) is _{i}_type else _{i}_normalize({name}))"
        for i, name in enumerate(fields)
    )

    code = f"def __init__(self, /{', ' + field_args or ''}):\n"
    return code + (field_init or " pass")


@_codegen
def _make__eq__(fields: list[str]) -> str:
    """Generates an ``__eq__`` method for a class with the specified fields.

    Args:
        fields: List of field names.
    """
    self_vals = ",".join(f"self.{name}" for name in fields)
    other_vals = ",".join(f"other.{name}" for name in fields)

    if self_vals:
        self_vals += ","
    if other_vals:
        other_vals += ","

    # In the future this could be a looser check, e.g. an __eq__ on the classes, which compares the fields
    code = f"""
    def __eq__(self, other):
        if self.__class__ is other.__class__:
            return ({self_vals}) == ({other_vals})
        return False
    """

    return dedent(code)


@_codegen
def _make__bool__(fields: list[str]) -> str:
    """Generates a ``__bool__`` method for a class with the specified fields.

    Args:
        fields: List of field names.
    """
    vals = ", ".join(f"self.{name}" for name in fields)

    code = f"""
    def __bool__(self):
        return any([{vals}])
    """

    return dedent(code)


@_codegen
def _make__hash__(fields: list[str]) -> str:
    """Generates a ``__hash__`` method for a class with the specified fields.

    Args:
        fields: List of field names.
    """
    vals = ", ".join(f"self.{name}" for name in fields)

    code = f"""
    def __hash__(self):
        return hash(({vals}))
    """

    return dedent(code)


def _patch_attributes(func: FunctionType, fields: list[str], start: int = 0) -> FunctionType:
    """Patches a function's attributes.

    Args:
        func: The function to patch.
        fields: List of field names to add.
        start: The starting index for patching. Defaults to 0.
    """
    return type(func)(
        func.__code__.replace(co_names=(*func.__code__.co_names[:start], *fields)),
        func.__globals__,
    )


def _generate_structure__init__(fields: list[Field]) -> FunctionType:
    """Generates an ``__init__`` method for a structure with the specified fields.

    Args:
        fields: List of field names.
    """
    mapping = _generate_co_mapping(fields)

    template: FunctionType = _make_structure__init__(len(fields))
    return type(template)(
        template.__code__.replace(
            co_names=_remap_co_values(template.__code__.co_names, mapping),
            co_varnames=_remap_co_values(template.__code__.co_varnames, mapping),
        ),
        template.__globals__ | _generate__init__globals(fields),
        argdefs=template.__defaults__,
    )


def _generate_structure__construct__(fields: list[str]) -> FunctionType:
    """Generates a ``__construct__`` function for a structure with the specified fields.

    Args:
        fields: List of field names.
    """
    return _patch_attributes(_make_structure__construct__(len(fields)), fields, 2)


def _generate_union__init__(fields: list[Field]) -> FunctionType:
    """Generates an ``__init__`` method for a union with the specified fields.

    Args:
        fields: List of field names.
    """
    mapping = _generate_co_mapping(fields)

    template: FunctionType = _make_union__init__(len(fields))
    return type(template)(
        template.__code__.replace(
            co_consts=_remap_co_values(template.__code__.co_consts, mapping),
            co_names=_remap_co_values(template.__code__.co_names, mapping),
            co_varnames=_remap_co_values(template.__code__.co_varnames, mapping),
        ),
        template.__globals__ | _generate__init__globals(fields),
        argdefs=template.__defaults__,
    )


def _write_field(fields: list[Field]) -> Field | None:
    """Return the field to write a union with the given fields by.

    This is its largest field. Of fields of the same size, it's preferably one that holds all bits, which a bit field or
    a structure might not, e.g. b of ``union { struct { uint8 x : 4; } s; uint8 b; }``. Then a structure before a bit
    field, the widest bit field, and a named field before an anonymous structure.
    """
    return max(
        fields,
        key=lambda e: (
            e.type.__size__ or 0,
            not e.bits,
            not issubclass(e.type, Structure),
            e.bits or 0,
            e.name is not None,
        ),
        default=None,
    )


def _write_union_bits(
    stream: BinaryIO, field: Field, value: int, buf: bytes, buf_endian: Endianness, endian: Endianness
) -> None:
    """Write a bit field of a union with the other bits of its storage unit, which are read from ``buf``.

    The other bits can belong to other fields, e.g. the high bits of b in ``union { uint8 a : 4; uint8 b; }``.
    """
    type_ = field.bits_type
    little = ENDIANNESS_TO_BYTEORDER_MAP[endian] == "little"
    unit = _set_bits(value, type_, 0, field.bits, little)

    # The other bits are written as if they're a bit field after it
    if other_bits := type_.__size__ * 8 - field.bits:
        buf_unit = type_._read(io.BytesIO(buf), endian=buf_endian)
        buf_little = ENDIANNESS_TO_BYTEORDER_MAP[buf_endian] == "little"
        other = _get_bits(buf_unit, type_, field.bits, other_bits, buf_little)
        unit |= _set_bits(other, type_, field.bits, other_bits, little)

    _write_unit(stream, type_, unit, endian)


def _get_bits(unit: int, type_: type[Int | Packed], bit_offset: int, bits: int, little: bool) -> int:
    """Return the value of a bit field from the value of its storage unit.

    Little endian puts the first bit field in the least significant bits and big endian in the most significant bits,
    e.g. ``0x21`` for ``uint8 a : 4, uint8 b : 4;`` is ``a = 1, b = 2`` in little endian and ``a = 2, b = 1`` in big
    endian.
    """
    shift = bit_offset if little else type_.__size__ * 8 - bit_offset - bits
    value = (unit >> shift) & ((1 << bits) - 1)
    if type_.__signed__:
        # Two's complement, e.g. 0b1111 is -1 in a signed field of 4 bits
        sign = 1 << (bits - 1)
        value = (value ^ sign) - sign
    return value


def _set_bits(value: int, type_: type[Int | Packed], bit_offset: int, bits: int, little: bool) -> int:
    """Return the bits of the value of a bit field at its position in its storage unit, like :func:`_get_bits`."""
    if type_.__signed__:
        if (value + (1 << (bits - 1))) >> bits:
            raise OverflowError(f"Value {int(value)} doesn't fit in a signed {bits}-bit field")
        value &= (1 << bits) - 1
    elif value >> bits:
        raise OverflowError(f"Value {int(value)} doesn't fit in an unsigned {bits}-bit field")

    return value << (bit_offset if little else type_.__size__ * 8 - bit_offset - bits)


def _write_unit(stream: BinaryIO, type_: type[Int | Packed], unit: int, endian: Endianness) -> None:
    """Write the value of a storage unit of bit fields."""
    if type_.__signed__:
        # The bits are combined unsigned, a signed type writes them in two's complement
        sign = 1 << (type_.__size__ * 8 - 1)
        unit = (unit ^ sign) - sign
    type_._write(stream, unit, endian=endian)


def _generate__init__globals(fields: list[Field]) -> dict[str, Any]:
    """Generates the default factories, types and conversion functions of fields for an ``__init__`` method.

    The generated code uses the names ``_0_default``, ``_0_type`` and ``_0_normalize`` for the first field, etc.

    Args:
        fields: List of fields.
    """
    result = {}
    for i, field in enumerate(fields):
        # Character bit fields are integers, e.g. 0xff for char c : 8
        type_ = field.bits_type if field.bits and issubclass(field.type, (Char, Wchar)) else field.type
        result[f"_{i}_default"] = _default_factory(type_)
        result[f"_{i}_type"] = type_
        result[f"_{i}_normalize"] = type_._normalize
    return result


def _default_factory(type_: type[BaseType]) -> Callable[[], Any]:
    """Return a function that returns default values of a type, which are only shared if they're immutable."""
    value = type_.__default__()
    return repeat(value).__next__ if isinstance(value, _IMMUTABLE_TYPES) else type_.__default__


def _generate_co_mapping(fields: list[Field]) -> dict[str, str]:
    """Generates a mapping of generated code object names to field names.

    The generated code uses names like ``_0``, ``_1``, etc. for fields. Return a mapping of these names to the actual
    field names, and of ``self`` to a name that no field has.

    Args:
        fields: List of field names.
    """
    # Fields can be named self, so prefix until there's no longer a clash
    instance = "self"
    while any(field._name == instance for field in fields):
        instance = f"_{instance}"

    return {"self": instance} | {f"_{i}": field._name for i, field in enumerate(fields)}


def _remap_co_values(value: tuple[Any, ...], mapping: dict[str, str]) -> tuple[Any, ...]:
    """Remaps code object values using a mapping.

    This is used to replace generated code object names with actual field names.

    Args:
        value: The original code object values.
        mapping: A mapping of generated code object names to field names.
    """
    # Only attempt to remap if the value is a string, otherwise return it as is
    # This is to avoid issues with trying to remap non-hashable types, and we only need to replace strings anyway
    return tuple(mapping.get(v, v) if isinstance(v, str) else v for v in value)


def _generate__eq__(fields: list[str]) -> FunctionType:
    """Generates an ``__eq__`` method for a class with the specified fields.

    Args:
        fields: List of field names.
    """
    return _patch_attributes(_make__eq__(len(fields)), fields, 1)


def _generate__bool__(fields: list[str]) -> FunctionType:
    """Generates a ``__bool__`` method for a class with the specified fields.

    Args:
        fields: List of field names.
    """
    return _patch_attributes(_make__bool__(len(fields)), fields, 1)


def _generate__hash__(fields: list[str]) -> FunctionType:
    """Generates a ``__hash__`` method for a class with the specified fields.

    Args:
        fields: List of field names.
    """
    return _patch_attributes(_make__hash__(len(fields)), fields, 1)
