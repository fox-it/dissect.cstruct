from __future__ import annotations

import contextlib
import functools
import struct
import warnings
from io import SEEK_CUR, BytesIO
from types import MethodType
from typing import TYPE_CHECKING, Any, BinaryIO, ClassVar, TypeVar, overload

from dissect.cstruct.exception import DefinitionError, EOFError, Error, ReadError, WriteError
from dissect.cstruct.expression import Expression
from dissect.cstruct.util import classproperty, metaproperty, normalize_endianness

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from typing_extensions import Self

    from dissect.cstruct.cstruct import AllowedEndianness, Endianness, cstruct
    from dissect.cstruct.types.char import Char, CharArray
    from dissect.cstruct.types.void import Void, VoidArray
    from dissect.cstruct.types.wchar import Wchar, WcharArray


EOF = -0xE0F  # Negative counts are illegal anyway, so abuse that for our EOF sentinel

_IMMUTABLE_TYPES = (int, float, bytes, str)

# Errors of values that can't be written, e.g. a number out of range or a missing field of a structure
_WRITE_ERRORS = (struct.error, OverflowError, TypeError, ValueError, AttributeError)


def _write_error(cls: MetaType, error: Exception) -> WriteError:
    """Return the error for a value of ``cls`` that can't be written, with the field names and indices that lead to
    the value, e.g. ``Cannot write header.size: ...`` or ``Cannot write uint8[2] at [1]: ...``.
    """
    breadcrumbs = getattr(error, "_cstruct_breadcrumbs", "")
    # A ``Cannot write uleb128: ...`` error of a dumps() in a custom type gets this prefix instead of its own
    error = getattr(error, "_cstruct_error", error)

    # ``uint8[2][1]`` would read as a two-dimensional array
    name = f"{cls.__name__} at " if breadcrumbs and issubclass(cls, BaseArray) else cls.__name__
    result = WriteError(f"Cannot write {name}{breadcrumbs}: {error}")
    result._cstruct_breadcrumbs = breadcrumbs
    result._cstruct_error = error
    return result


class MetaType(type):
    """Base metaclass for cstruct type classes."""

    __cs__: cstruct
    """The cstruct instance this type class belongs to."""
    __size__: int | None
    """The size of the type in bytes. Can be ``None`` for dynamic sized types."""
    __dynamic__: bool
    """Whether or not the type is dynamically sized."""
    __alignment__: int | None
    """The alignment of the type in bytes. A value of ``None`` will be treated as 1-byte aligned."""

    # This must be the actual type, but since Array is a subclass of BaseType, we correct this at the bottom of the file
    __ArrayType__: type[BaseArray] = "Array"
    """The array type for this type class."""

    def __call__(cls, /, *args, **kwargs) -> Self:  # type: ignore
        """Create a value of this type like its Python base type does, or parse it from data.

        A bytes-like or file-like object is parsed, e.g. ``uint16(b"\\x01\\x00")`` is 1. Other values are given to the
        Python base type, e.g. ``uint16("1")`` is 1 like ``int("1")``. Some types have exceptions, e.g. ``char(0x41)``
        is ``b"A"``.
        """
        if len(args) == 1 and not kwargs:
            # Fast path for the most common case without keyword arguments
            obj = args[0]
            if type(obj) in _BUFFER_TYPES:
                return cls._read(BytesIO(obj), endian=cls.__cs__.endian)

            if isinstance(obj, int):
                # E.g. uint32(1)
                return type.__call__(cls, obj)

            if hasattr(obj, "read") and not isinstance(obj, cls):
                return cls._read(obj, endian=cls.__cs__.endian)

            if not _is_buffer_type(obj):
                # E.g. initializing with a value
                return type.__call__(cls, obj)

        if len(args) == 1 and not isinstance(obj := args[0], cls):
            if type(obj) not in _BUFFER_TYPES and hasattr(obj, "read"):
                endian = (
                    normalize_endianness(endian) if (endian := kwargs.get("endian")) is not None else cls.__cs__.endian
                )
                return cls._read(obj, endian=endian)

            if _is_buffer_type(obj):
                return cls.reads(obj, endian=kwargs.get("endian"))

        return type.__call__(cls, *args, **kwargs)

    @overload
    def __getitem__(cls: type[Char], num_entries: int | str | Expression | None) -> type[CharArray]: ...

    @overload
    def __getitem__(cls: type[Wchar], num_entries: int | str | Expression | None) -> type[WcharArray]: ...

    @overload
    def __getitem__(cls: type[Void], num_entries: int | str | Expression | None) -> type[VoidArray]: ...

    @overload
    def __getitem__(cls: type[T], num_entries: int | str | Expression | None) -> type[Array[T]]: ...

    def __getitem__(cls, num_entries: int | str | Expression | None) -> type[BaseArray]:
        """Create a new array with the given number of entries."""
        if isinstance(num_entries, str):
            num_entries = Expression(num_entries)
            with contextlib.suppress(Exception):
                num_entries = num_entries.evaluate(cls.__cs__)

        return cls.__cs__._make_array(cls, num_entries)

    def __bool__(cls) -> bool:
        """Type class is always truthy."""
        return True

    def __len__(cls) -> int:
        """Return the byte size of the type."""
        if cls.__size__ is None:
            raise TypeError("Dynamic size")

        return cls.__size__

    def __default__(cls) -> Self:  # type: ignore
        """Return the default value of this type."""
        return cls()

    def _normalize(cls, value: Any) -> Any:
        """Internal function for converting a value that is given to a field of this type when a structure is created.

        Calls the type, so a field accepts the same values, e.g. ``uint16("1")`` and ``uint16(b"\\x01\\x00")``.
        More bytes than the type needs raise a ``ValueError``, e.g. ``b"\\x01\\x00\\x02"`` for a ``uint16`` field.

        Args:
            value: The value to convert, never ``None``.
        """
        if isinstance(value, _BUFFER_TYPES):
            stream = BytesIO(value)
            result = cls._read(stream, endian=cls.__cs__.endian)
            if (size := stream.tell()) != len(value):
                raise ValueError(f"Expected {size} bytes for {cls.__name__}, got {len(value)} instead.")
            return result
        return cls(value)

    def reads(cls: type[T], data: bytes | memoryview | bytearray, *, endian: AllowedEndianness | None = None) -> T:
        """Parse the given data from a bytes-like object.

        Args:
            data: Bytes-like object to parse.
            endian: The endianness to use when parsing (little, big, network, <, >, !, @ or =).
                    When omitted, the cstruct instance's current endianness is used.

        Returns:
            The parsed value of this type.
        """
        endian = normalize_endianness(endian) if endian is not None else cls.__cs__.endian
        return cls._read(BytesIO(data), endian=endian)

    def read(
        cls: type[T], obj: BinaryIO | bytes | memoryview | bytearray, *, endian: AllowedEndianness | None = None
    ) -> T:
        """Parse the given data.

        Args:
            obj: Data to parse. Can be a bytes-like object or a file-like object.
            endian: The endianness to use when parsing (little, big, network, <, >, !, @ or =).
                    When omitted, the cstruct instance's current endianness is used.

        Returns:
            The parsed value of this type.
        """
        if _is_buffer_type(obj):
            return cls.reads(obj, endian=endian)

        if not hasattr(obj, "read"):
            raise TypeError("Invalid object type")

        endian = normalize_endianness(endian) if endian is not None else cls.__cs__.endian
        return cls._read(obj, endian=endian)

    def write(cls, stream: BinaryIO, value: Any, *, endian: AllowedEndianness | None = None) -> int:
        """Write a value to a writable file-like object.

        Args:
            stream: File-like objects that supports writing.
            value: Value to write.
            endian: The endianness to use when parsing (little, big, network, <, >, !, @ or =).
                    When omitted, the cstruct instance's current endianness is used.

        Returns:
            The amount of bytes written.
        """
        if not hasattr(stream, "write"):
            raise TypeError("Invalid object type")

        endian = normalize_endianness(endian) if endian is not None else cls.__cs__.endian

        try:
            return cls._write(stream, value, endian=endian)
        except (OSError, DefinitionError):
            raise
        except _WRITE_ERRORS as e:
            raise _write_error(cls, e) from e

    def dumps(cls, value: Any, *, endian: AllowedEndianness | None = None) -> bytes:
        """Dump a value to a byte string.

        Args:
            value: Value to dump.
            endian: The endianness to use when parsing (little, big, network, <, >, !, @ or =).
                    When omitted, the cstruct instance's current endianness is used.

        Returns:
            The raw bytes of this type.
        """
        endian = normalize_endianness(endian) if endian is not None else cls.__cs__.endian

        out = BytesIO()
        try:
            cls._write(out, value, endian=endian)
        except DefinitionError:
            raise
        except _WRITE_ERRORS as e:
            raise _write_error(cls, e) from e
        return out.getvalue()

    def _read(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> Self:  # type: ignore
        """Internal function for reading value.

        Must be implemented per type.

        Args:
            stream: The stream to read from.
            context: Optional reading context.
            endian: The endianness to use when parsing (little, big, network, <, >, !, @ or =).
        """
        raise NotImplementedError

    def _read_array(
        cls, stream: BinaryIO, count: int, *, context: dict[str, Any] | None = None, endian: Endianness
    ) -> list[Self]:  # type: ignore
        """Internal function for reading array values.

        Allows type implementations to do optimized reading for their type.

        Args:
            stream: The stream to read from.
            count: The amount of values to read.
            context: Optional reading context.
            endian: The endianness to use when parsing (little, big, network, <, >, !, @ or =).
        """
        result = []
        if count == EOF:
            while not _is_eof(stream):
                result.append(cls._read(stream, context=context, endian=endian))
            return result

        # This is purposefully a simple loop
        # PyPy will pre-allocate the list for a list comprehension ahead of time, which will cause huge allocations in
        # case wrong count is read, instead of causing an EOFError when trying to read the type.
        for _ in range(count):
            result.append(cls._read(stream, context=context, endian=endian))  # noqa: PERF401
        return result

    def _read_0(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> list[Self]:
        """Internal function for reading null-terminated data.

        "Null" is type specific, so must be implemented per type.

        Args:
            stream: The stream to read from.
            context: Optional reading context.
            endian: The endianness to use when parsing (little, big, network, <, >, !, @ or =).
        """
        raise NotImplementedError

    def _write(cls, stream: BinaryIO, data: Any, *, endian: Endianness) -> int:
        raise NotImplementedError

    def _write_array(cls, stream: BinaryIO, array: list[Self], *, endian: Endianness) -> int:  # type: ignore
        """Internal function for writing arrays.

        Allows type implementations to do optimized writing for their type.

        Args:
            stream: The stream to read from.
            array: The array to write.
            endian: The endianness to use when parsing (little, big, network, <, >, !, @ or =).
        """
        write = cls._write
        size = 0
        for i, entry in enumerate(array):
            try:
                size += write(stream, entry, endian=endian)
            except _WRITE_ERRORS as e:  # noqa: PERF203
                # Prefix the index of the entry, e.g. ``.y`` to ``[1].y``
                e._cstruct_breadcrumbs = f"[{i}]" + getattr(e, "_cstruct_breadcrumbs", "")
                raise
        return size

    def _write_0(cls, stream: BinaryIO, array: list[Self], *, endian: Endianness) -> int:  # type: ignore
        """Internal function for writing null-terminated arrays.

        Allows type implementations to do optimized writing for their type.

        Args:
            stream: The stream to read from.
            array: The array to write.
            endian: The endianness to use when parsing (little, big, network, <, >, !, @ or =).
        """
        return cls._write_array(stream, [*array, cls.__default__()], endian=endian)

    @metaproperty
    def cs(cls) -> cstruct:
        """Access the cstruct object for this type."""
        warnings.warn(
            "The 'cs' property is deprecated, use '__cs__' instead.",
            DeprecationWarning,
            stacklevel=3,
        )
        return cls.__cs__

    @metaproperty
    def size(cls) -> int | None:
        """Access the size of this type."""
        warnings.warn(
            "The 'size' property is deprecated, use '__size__', len(cls) or sizeof(cls) instead.",
            DeprecationWarning,
            stacklevel=3,
        )
        return cls.__size__

    @metaproperty
    def dynamic(cls) -> bool:
        """Access whether this type is dynamically sized."""
        warnings.warn(
            "The 'dynamic' property is deprecated, use '__dynamic__' instead.",
            DeprecationWarning,
            stacklevel=3,
        )
        return cls.__dynamic__

    @metaproperty
    def alignment(cls) -> int | None:
        """Access the alignment of this type."""
        warnings.warn(
            "The 'alignment' property is deprecated, use '__alignment__' instead.",
            DeprecationWarning,
            stacklevel=3,
        )
        return cls.__alignment__

    @metaproperty
    def ArrayType(cls) -> type[BaseArray]:
        """Access the array type of this type."""
        warnings.warn(
            "The 'ArrayType' property is deprecated, use '__ArrayType__' instead.",
            DeprecationWarning,
            stacklevel=3,
        )
        return cls.__ArrayType__


class _overload:
    """Descriptor to use on the ``write`` and ``dumps`` methods on cstruct types.

    Allows for calling these methods on both the type and instance.

    Example:
        >>> int32.dumps(123)
        b'\\x7b\\x00\\x00\\x00'
        >>> int32(123).dumps()
        b'\\x7b\\x00\\x00\\x00'
    """

    def __init__(self, func: Callable[..., Any], method: Callable[..., Any]) -> None:
        self.func = func
        self.method = method

    def __get__(self, instance: BaseType | None, owner: type[BaseType]) -> Callable[..., Any]:
        if instance is None:
            return functools.partial(self.func, owner)
        return MethodType(self.method, instance)


def _instance_dumps(self: BaseType, *, endian: AllowedEndianness | None = None) -> bytes:
    warnings.warn(
        "The 'dumps' method on instances is deprecated, use 'dumps(obj)' or 'cls.dumps(obj)' instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return MetaType.dumps(self.__class__, self, endian=endian)


def _instance_write(self: BaseType, stream: BinaryIO, *, endian: AllowedEndianness | None = None) -> int:
    warnings.warn(
        "The 'write' method on instances is deprecated, use 'cls.write(stream, obj)' instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return MetaType.write(self.__class__, stream, self, endian=endian)


class BaseType(metaclass=MetaType):
    """Base class for cstruct type classes."""

    if TYPE_CHECKING:

        def __init__(self, /, *args, **kwargs) -> None: ...

    dumps = _overload(MetaType.dumps, _instance_dumps)
    write = _overload(MetaType.write, _instance_write)

    def __len__(self) -> int:
        """Return the byte size of the type."""
        if self.__class__.__size__ is None:
            raise TypeError("Dynamic size")

        return self.__class__.__size__


T = TypeVar("T", bound=BaseType)


class BaseArray(BaseType):
    """Implements a fixed or dynamically sized array type.

    Example:
        When using the default C-style parser, the following syntax is supported:

            x[3] -> 3 -> static length.
            x[] -> None -> null-terminated.
            x[expr] -> expr -> dynamic length.
    """

    __type__: ClassVar[type[BaseType]]
    __num_entries__: ClassVar[int | Expression | None]
    __null_terminated__: ClassVar[bool]

    @classmethod
    def __default__(cls) -> BaseType:
        count = cls.__num_entries__ if isinstance(cls.__num_entries__, int) else 0
        if isinstance(value := cls.__type__.__default__(), _IMMUTABLE_TYPES):
            return type.__call__(cls, [value] * count)
        return type.__call__(cls, [cls.__type__.__default__() for _ in range(count)])

    @classmethod
    def _read(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> list[BaseType]:
        if cls.__null_terminated__:
            return cls.__type__._read_0(stream, context=context, endian=endian)

        return cls.__type__._read_array(stream, cls._num_entries(context), context=context, endian=endian)

    @classmethod
    def _num_entries(cls, context: dict[str, Any] | None) -> int:
        """Return the number of entries to read for this (non null-terminated) array type."""
        if isinstance(cls.__num_entries__, int):
            return max(0, cls.__num_entries__)

        if cls.__num_entries__ is None:
            return EOF

        try:
            return max(0, cls.__num_entries__.evaluate(cls.__cs__, context))
        except Error:
            # E.g. an unknown identifier, which is also what EOF evaluates to
            if cls.__num_entries__.expression != "EOF":
                raise
            return EOF
        except (ArithmeticError, ValueError) as e:
            # E.g. a division by a field that is zero
            raise ReadError(f"Invalid array size '{cls.__num_entries__.expression}': {e}") from e

    @classmethod
    def _write(cls, stream: BinaryIO, data: list[Any], *, endian: Endianness) -> int:
        if not isinstance(data, list) or (isinstance(cls.__num_entries__, int) and len(data) != cls.__num_entries__):
            # E.g. a tuple, or a list of another size
            data = cls._entries(data)

        try:
            if cls.__null_terminated__:
                return cls.__type__._write_0(stream, data, endian=endian)

            return cls.__type__._write_array(stream, data, endian=endian)
        except _WRITE_ERRORS as e:
            if hasattr(e, "_cstruct_breadcrumbs"):
                raise
            error = e

        # E.g. struct.pack of all entries of a uint8[2] at once doesn't tell the index, so write them one by one,
        # outside the except clause so that the error doesn't chain to the first one
        MetaType._write_array(cls.__type__, BytesIO(), data, endian=endian)
        raise error

    @classmethod
    def _entries(cls, data: list[Any] | tuple[Any, ...]) -> list[Any] | tuple[Any, ...]:
        """Internal function for checking the entries of an array, and padding them to its fixed number of entries.

        Args:
            data: The entries of the array.
        """
        if not isinstance(data, (list, tuple)):
            # E.g. bytes, which aren't converted to entries
            raise TypeError(f"Expected a list, got {type(data).__name__}")

        # Also an array of entries with a dynamic size, e.g. LEB128 or a structure, has a fixed number of entries
        if isinstance(cls.__num_entries__, int) and (remaining := cls.__num_entries__ - (actual_size := len(data))):
            if remaining < 0:
                raise WriteError(f"Expected static array size {cls.__num_entries__}, got {actual_size} instead.")
            data = [*data, *[cls.__type__.__default__()] * remaining]

        return data

    @classproperty
    def type(cls) -> type[BaseType]:
        """Access the array element type."""
        warnings.warn(
            "The 'type' property is deprecated, use '__type__' instead.",
            DeprecationWarning,
            stacklevel=3,
        )
        return cls.__type__

    @classproperty
    def num_entries(cls) -> int | Expression | None:
        """Access the number of entries for this array type."""
        warnings.warn(
            "The 'num_entries' property is deprecated, use '__num_entries__' instead.",
            DeprecationWarning,
            stacklevel=3,
        )
        return cls.__num_entries__

    @classproperty
    def null_terminated(cls) -> bool:
        """Access whether this array type is null-terminated."""
        warnings.warn(
            "The 'null_terminated' property is deprecated, use '__null_terminated__' instead.",
            DeprecationWarning,
            stacklevel=3,
        )
        return cls.__null_terminated__


class ArrayMetaType(MetaType):
    """Metaclass for array types."""

    def __call__(cls: type[T], *args, **kwargs) -> T:
        if len(args) == 1 and not kwargs:
            # Handle a few fast path cases
            obj = args[0]
            if hasattr(obj, "read") and not isinstance(obj, cls):
                # E.g. uint8[4](fh)
                return cls._read(obj, endian=cls.__cs__.endian)

            if type(obj) in _BUFFER_TYPES:
                # E.g. uint8[4](b"\x01\x02\x03\x04")
                return cls._read(BytesIO(obj), endian=cls.__cs__.endian)

            if not isinstance(obj, (list, tuple)):
                # E.g. uint8[4](x for x in range(4))
                if isinstance(obj, _BUFFER_TYPES):
                    # E.g. uint8[4](char[4](b"abcd"))
                    return cls._read(BytesIO(obj), endian=cls.__cs__.endian)

                # list() would give the characters of a string, and a less clear error for an int
                if isinstance(obj, (int, str)):
                    # E.g. uint8[4]("ab")
                    raise TypeError(f"Cannot create {cls.__name__} from {type(obj).__name__}")

                # E.g. a generator, which has no length
                obj = list(obj)

            # E.g. initializing with a list-like
            # Pad to the correct number of entries if the given value is too short
            if isinstance(num_entries := cls.__num_entries__, int) and (actual_size := len(obj)) != num_entries:
                # E.g. uint8[4]([1, 2])
                if actual_size > num_entries:
                    # E.g. uint8[2]([1, 2, 3])
                    raise ValueError(f"Expected static array size {num_entries}, got {actual_size} instead.")

                # Fill the default value, so that mutable entries like structures aren't shared
                result = cls.__default__()
                result[:actual_size] = obj
                return result

            return type.__call__(cls, obj)

        if not args and not kwargs:
            # Default value
            # E.g. uint8[4]()
            return cls.__default__()

        # Everything else
        # E.g. uint8[4](b"\x01\x02\x03\x04", endian=">")
        return MetaType.__call__(cls, *args, **kwargs)


class Array(list[T], BaseArray, metaclass=ArrayMetaType):
    if TYPE_CHECKING:
        # E.g. uint8[2]([1, 2]), uint8[2](b"\x01\x02", endian=">") or uint8[2](fh)
        def __init__(self, value: Iterable[Any] = ..., /, *, endian: AllowedEndianness | None = None) -> None: ...

    @classmethod
    def _read(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> list[T]:
        return type.__call__(cls, super()._read(stream, context=context, endian=endian))


_BUFFER_TYPES = (bytes, memoryview, bytearray)


def _is_buffer_type(value: object) -> bool:
    return isinstance(value, _BUFFER_TYPES)


def _is_seekable(stream: BinaryIO) -> bool:
    try:
        return stream.seekable()
    except Exception:
        return False


def _read_null_terminated(stream: BinaryIO, width: int) -> bytes:
    """Read data up to a null terminator of the given width from a seekable stream, in chunks.

    Leaves the stream just after the terminator.
    """
    terminator = b"\x00" * width
    buf = []
    while True:
        chunk = stream.read(128 * width)
        if not isinstance(chunk, (bytes, bytearray)):
            # E.g. a memoryview, which doesn't support find()
            chunk = bytes(chunk)

        # Find a terminator that is aligned on an item
        idx = chunk.find(terminator)
        while idx != -1 and idx % width:
            idx = chunk.find(terminator, idx + 1)

        if idx != -1:
            buf.append(chunk[:idx])
            stream.seek(idx + width - len(chunk), SEEK_CUR)
            return b"".join(buf)

        if not chunk or len(chunk) % width:
            # The end of the stream, possibly with a partial item
            raise EOFError(f"Read {len(chunk) % width} bytes, but expected {width}")

        buf.append(chunk)


def _is_eof(stream: BinaryIO) -> bool:
    """Check if the stream has reached EOF."""
    pos = stream.tell()
    stream.read(1)

    if stream.tell() == pos:
        return True

    stream.seek(pos)
    return False


# As mentioned in the BaseType class, we correctly set the type here
MetaType.__ArrayType__ = Array
