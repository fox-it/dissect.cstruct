from __future__ import annotations

import struct
import sys
from functools import lru_cache
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Literal

    from dissect.cstruct.cstruct import AllowedEndianness, Endianness
    from dissect.cstruct.types.base import BaseType
    from dissect.cstruct.types.structure import Structure


ENDIANNESS_TO_BYTEORDER_MAP: dict[AllowedEndianness, Literal["big", "little"]] = {
    "<": "little",
    ">": "big",
    "!": "big",
    "@": sys.byteorder,
    "=": sys.byteorder,
    "network": "big",
    "little": "little",
    "big": "big",
}

ENDIANNESS_MAP: dict[AllowedEndianness, Endianness] = {
    "<": "<",
    ">": ">",
    "!": "!",
    "@": "@",
    "=": "=",
    "network": "!",
    "little": "<",
    "big": ">",
}


def normalize_endianness(endian: AllowedEndianness) -> Endianness:
    """Normalize an endianness string to one of the standard format characters."""
    try:
        return ENDIANNESS_MAP[endian]
    except KeyError:
        raise ValueError(
            f"Invalid endianness: {endian!r}, expected one of {', '.join(ENDIANNESS_MAP.keys())}"
        ) from None


class classproperty:
    def __init__(self, fget: classmethod) -> None:
        self.fget = fget

    def __get__(self, obj: object | None, owner: type) -> Any:
        return self.fget(owner)


class metaproperty:
    """Property of a metaclass, which a class can replace with an attribute of its own.

    A regular property prevents that, e.g. a class can't have a property or enum member named ``size`` if its metaclass
    has a property with that name.
    """

    def __init__(self, fget: Callable[[Any], Any]) -> None:
        self.fget = fget

    def __get__(self, obj: type | None, owner: type) -> Any:
        return self if obj is None else self.fget(obj)


@lru_cache(1024)
def _struct(endian: str, fmt: str) -> struct.Struct:
    return struct.Struct(f"{endian}{fmt}")


def pack(value: int, size: int | None = None, endian: AllowedEndianness = "little") -> bytes:
    """Pack an integer value to a given bit size, endianness.

    Arguments:
        value: Value to pack.
        size: Integer size in bits.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
    """
    if endian not in ENDIANNESS_TO_BYTEORDER_MAP:
        raise ValueError(f"Invalid endianness: {endian!r} (should be little, big, network, <, >, !, @ or =)")

    if not size:
        # Without a size, use the smallest size that fits the value.
        # Signed values need a sign bit on top of the magnitude bits,
        # and 0 still needs a byte.
        bits = (value + 1).bit_length() + 1 if value < 0 else value.bit_length()
        size = max(1, (bits + 7) // 8)
    else:
        size = (size + 7) // 8
    return value.to_bytes(size, ENDIANNESS_TO_BYTEORDER_MAP[endian], signed=value < 0)


def unpack(value: bytes, size: int | None = None, endian: AllowedEndianness = "little", sign: bool = False) -> int:
    """Unpack an integer value from a given bit size, endianness and sign.

    Arguments:
        value: Value to unpack.
        size: Integer size in bits.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
        sign: Signedness of the integer.
    """
    if size and len(value) != size // 8:
        raise ValueError(f"Invalid byte value, expected {size // 8} bytes, got {len(value)} bytes")

    if endian not in ENDIANNESS_TO_BYTEORDER_MAP:
        raise ValueError(f"Invalid endianness: {endian!r} (should be little, big, network, <, >, !, @ or =)")

    return int.from_bytes(value, ENDIANNESS_TO_BYTEORDER_MAP[endian], signed=sign)


def p8(value: int, endian: AllowedEndianness = "little") -> bytes:
    """Pack an 8 bit integer.

    Arguments:
        value: Value to pack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
    """
    return pack(value, 8, endian)


def p16(value: int, endian: AllowedEndianness = "little") -> bytes:
    """Pack a 16 bit integer.

    Arguments:
        value: Value to pack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
    """
    return pack(value, 16, endian)


def p32(value: int, endian: AllowedEndianness = "little") -> bytes:
    """Pack a 32 bit integer.

    Arguments:
        value: Value to pack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
    """
    return pack(value, 32, endian)


def p64(value: int, endian: AllowedEndianness = "little") -> bytes:
    """Pack a 64 bit integer.

    Arguments:
        value: Value to pack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
    """
    return pack(value, 64, endian)


def pf16(value: float, endian: AllowedEndianness = "little") -> bytes:
    """Pack a 16 bit float.

    Arguments:
        value: Value to pack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
    """
    return _struct(normalize_endianness(endian), "e").pack(value)


def pf32(value: float, endian: AllowedEndianness = "little") -> bytes:
    """Pack a 32 bit float.

    Arguments:
        value: Value to pack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
    """
    return _struct(normalize_endianness(endian), "f").pack(value)


def pf64(value: float, endian: AllowedEndianness = "little") -> bytes:
    """Pack a 64 bit float.

    Arguments:
        value: Value to pack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
    """
    return _struct(normalize_endianness(endian), "d").pack(value)


def u8(value: bytes, endian: AllowedEndianness = "little", sign: bool = False) -> int:
    """Unpack an 8 bit integer.

    Arguments:
        value: Value to unpack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
        sign: Signedness of the integer.
    """
    return unpack(value, 8, endian, sign)


def u16(value: bytes, endian: AllowedEndianness = "little", sign: bool = False) -> int:
    """Unpack a 16 bit integer.

    Arguments:
        value: Value to unpack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
        sign: Signedness of the integer.
    """
    return unpack(value, 16, endian, sign)


def u32(value: bytes, endian: AllowedEndianness = "little", sign: bool = False) -> int:
    """Unpack a 32 bit integer.

    Arguments:
        value: Value to unpack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
        sign: Signedness of the integer.
    """
    return unpack(value, 32, endian, sign)


def u64(value: bytes, endian: AllowedEndianness = "little", sign: bool = False) -> int:
    """Unpack a 64 bit integer.

    Arguments:
        value: Value to unpack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
        sign: Signedness of the integer.
    """
    return unpack(value, 64, endian, sign)


def f16(value: bytes, endian: AllowedEndianness = "little") -> float:
    """Unpack a 16 bit float.

    Arguments:
        value: Value to unpack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
    """
    return _struct(normalize_endianness(endian), "e").unpack(value)[0]


def f32(value: bytes, endian: AllowedEndianness = "little") -> float:
    """Unpack a 32 bit float.

    Arguments:
        value: Value to unpack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
    """
    return _struct(normalize_endianness(endian), "f").unpack(value)[0]


def f64(value: bytes, endian: AllowedEndianness = "little") -> float:
    """Unpack a 64 bit float.

    Arguments:
        value: Value to unpack.
        endian: Endianness to use (little, big, network, <, >, !, @ or =).
    """
    return _struct(normalize_endianness(endian), "d").unpack(value)[0]


def swap(value: int, size: int) -> int:
    """Swap the endianness of an integer with a given bit size.

    Arguments:
        value: Integer to swap.
        size: Integer size in bits.
    """
    return unpack(pack(value, size, ">"), size, "<")


def swap16(value: int) -> int:
    """Swap the endianness of a 16 bit integer.

    Arguments:
        value: Integer to swap.
    """
    return swap(value, 16)


def swap32(value: int) -> int:
    """Swap the endianness of a 32 bit integer.

    Arguments:
        value: Integer to swap.
    """
    return swap(value, 32)


def swap64(value: int) -> int:
    """Swap the endianness of a 64 bit integer.

    Arguments:
        value: Integer to swap.
    """
    return swap(value, 64)


def sizeof(type_: type[BaseType] | BaseType) -> int:
    """Get the size of a type in bytes."""
    return len(type_)


def offsetof(type_: type[Structure], name: str) -> int:
    """Get the offset of a field in a structure or union, like ``offsetof`` in C.

    Like in C, the fields of an anonymous nested structure or union are fields of the type that contains it.
    """
    from dissect.cstruct.types.structure import Structure, Union

    if not issubclass(type_, Structure):
        raise TypeError(f"Type '{type_.__name__}' is not a structure")
    if (member := type_.__members__.get(name)) is None:
        raise ValueError(f"Structure '{type_.__name__}' does not have a field named '{name}'")
    if member.bits:
        # Like in C, e.g. b of uint16 a : 4, uint16 b : 4; doesn't start at a byte
        raise ValueError(f"Field '{name}' of structure '{type_.__name__}' is a bit field")

    field = next(
        field
        for field in type_.__fields__
        if field is member or (field.name is None and field.type.__members__.get(name) is member)
    )

    # The fields of a union start at the start of the union, unless they have an offset of their own
    offset = 0 if field.offset is None and issubclass(type_, Union) else field.offset
    if offset is None:
        raise ValueError(f"Field '{name}' of structure '{type_.__name__}' does not have a known offset")

    return offset if field is member else offset + offsetof(field.type, name)
