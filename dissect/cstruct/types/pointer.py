from __future__ import annotations

from functools import cache
from typing import TYPE_CHECKING, Any, BinaryIO, Generic, TypeVar, overload

from dissect.cstruct.exception import EOFError, NullPointerDereference
from dissect.cstruct.types.base import BaseType, normalize_endianness
from dissect.cstruct.types.char import Char
from dissect.cstruct.types.void import Void
from dissect.cstruct.types.wchar import Wchar

if TYPE_CHECKING:
    from collections.abc import Callable

    from typing_extensions import Never, Self

    from dissect.cstruct.cstruct import AllowedEndianness, Endianness
    from dissect.cstruct.types.char import CharArray
    from dissect.cstruct.types.wchar import WcharArray

# Covariant, because a pointer only reads its type, e.g. a Pointer[uint8] is a Pointer[BaseType]
T_co = TypeVar("T_co", bound=BaseType, covariant=True)


class Pointer(int, BaseType, Generic[T_co]):
    """Pointer to some other type."""

    __type__: type[T_co]
    __stream: BinaryIO | None
    __context: dict[str, Any] | None
    __endian: Endianness

    def __new__(
        cls,
        value: int,
        stream: BinaryIO | None = None,
        *,
        context: dict[str, Any] | None = None,
        endian: Endianness | None = None,
    ) -> Self:
        if stream is None and isinstance(value, Pointer):
            # Keep the stream, so that e.g. a pointer of another type can still be dereferenced
            stream, context, endian = value.__stream, value.__context, value.__endian

        obj = super().__new__(cls, value)
        obj.__stream = stream
        obj.__context = context
        obj.__endian = endian if endian is not None else cls.__cs__.endian
        obj.dereference = cache(obj.dereference)
        return obj

    def __repr__(self) -> str:
        return f"<{self.__type__.__name__}* @ {self:#x}>"

    def __str__(self) -> str:
        return str(self.dereference())

    def __getattr__(self, attr: str) -> Any:
        return getattr(self.dereference(), attr)

    @staticmethod
    def __op(op: Callable[[int, int], int]) -> Callable[[Self, int], Self]:
        def method(self: Self, other: int) -> Self:
            return type.__call__(
                self.__class__,
                op(self, other),
                self.__stream,
                context=self.__context,
                endian=self.__endian,
            )

        return method

    __add__ = __op(int.__add__)
    __sub__ = __op(int.__sub__)
    __mul__ = __op(int.__mul__)
    __floordiv__ = __op(int.__floordiv__)
    __mod__ = __op(int.__mod__)
    __pow__ = __op(int.__pow__)
    __lshift__ = __op(int.__lshift__)
    __rshift__ = __op(int.__rshift__)
    __and__ = __op(int.__and__)
    __xor__ = __op(int.__xor__)
    __or__ = __op(int.__or__)

    @classmethod
    def __default__(cls) -> Self:
        return cls.__new__(cls, cls.__cs__.pointer.__default__())

    @classmethod
    def _read(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> Self:
        return cls.__new__(
            cls,
            cls.__cs__.pointer._read(stream, context=context, endian=endian),
            stream,
            context=context,
            endian=endian,
        )

    @classmethod
    def _write(cls, stream: BinaryIO, data: int, *, endian: Endianness) -> int:
        return cls.__cs__.pointer._write(stream, data, endian=endian)

    # E.g. Pointer[Any], which would otherwise match the void overload below and give None
    @overload
    def dereference(self: Pointer[Never], *, endian: AllowedEndianness | None = None) -> Any: ...

    @overload
    def dereference(self: Pointer[Void], *, endian: AllowedEndianness | None = None) -> None: ...

    @overload
    def dereference(self: Pointer[Char], *, endian: AllowedEndianness | None = None) -> CharArray: ...

    @overload
    def dereference(self: Pointer[Wchar], *, endian: AllowedEndianness | None = None) -> WcharArray: ...

    @overload
    def dereference(self, *, endian: AllowedEndianness | None = None) -> T_co: ...

    def dereference(self, *, endian: AllowedEndianness | None = None) -> T_co | CharArray | WcharArray | None:
        """Dereference the pointer and read the value it points to.

        Args:
            endian: Optional endianness to use when reading the value.
                    If not provided, the endianness used when reading the pointer itself will be used.
        """
        if self == 0 or self.__stream is None:
            raise NullPointerDereference

        endian = normalize_endianness(endian) if endian is not None else self.__endian
        if issubclass(self.__type__, Void):
            return None

        position = self.__stream.tell()

        try:
            self.__stream.seek(self)
        except OverflowError:
            raise EOFError(f"Offset {int(self):#x} is beyond the end of the stream") from None

        if issubclass(self.__type__, (Char, Wchar)):
            # This makes the assumption that a char or wchar pointer is a null-terminated string
            value = self.__type__[None]._read(self.__stream, context=self.__context, endian=endian)
        else:
            value = self.__type__._read(self.__stream, context=self.__context, endian=endian)

        # Restore the stream position after reading the value
        self.__stream.seek(position)
        return value
