from __future__ import annotations

import sys
from enum import EnumMeta, IntEnum, IntFlag
from typing import TYPE_CHECKING, Any, BinaryIO, TypeVar, overload

from dissect.cstruct.exception import DefinitionError
from dissect.cstruct.types.base import BaseType, MetaType

if TYPE_CHECKING:
    from typing_extensions import Self

    from dissect.cstruct.cstruct import Endianness, cstruct
    from dissect.cstruct.types.base import Array


PY_311 = sys.version_info >= (3, 11, 0)
PY_312 = sys.version_info >= (3, 12, 0)

_S = TypeVar("_S")


class EnumMetaType(EnumMeta, MetaType):
    __type__: type[BaseType]
    __original__: EnumMetaType
    """The enum this enum is a copy of, or the enum itself."""

    @overload
    def __call__(cls, value: cstruct, name: str, type_: type[BaseType], *args, **kwargs) -> type[Enum]: ...

    @overload
    def __call__(cls: type[_S], value: int | BinaryIO | bytes) -> _S: ...

    def __call__(
        cls,
        value: cstruct | int | BinaryIO | bytes | None = None,
        name: str | None = None,
        type_: type[BaseType] | None = None,
        *args,
        **kwargs,
    ) -> Enum | type[Enum]:
        if name is None:
            if value is None:
                value = cls.__type__.__default__()

            if not isinstance(value, int):
                # value is a parsable value
                value = cls.__type__(value, **kwargs)

            # Fast path for known values
            if type(value) is not cls and (member := cls._value2member_map_.get(value)) is not None:
                return member

            # E.g. a member of another enum, which doesn't hash like its value
            return super().__call__(value if type(value) is cls else int(value))

        # We are constructing a new Enum class
        # cs is the cstruct instance, but we can't isinstance check it due to circular imports
        cs = value
        if not issubclass(type_, int):
            raise DefinitionError("Enum can only be created from int type")

        try:
            enum_cls = super().__call__(name, *args, **kwargs)
        except (TypeError, ValueError) as e:
            # E.g. for a member named mro, which is a method of every class
            raise DefinitionError(f"Invalid enum: {e}") from None

        # Python leaves out members with some names, e.g. __name__
        if reserved := [member for member in args[0] if member not in enum_cls.__members__]:
            raise DefinitionError(f"Invalid enum: member name {reserved[0]!r} is reserved")

        enum_cls.__cs__ = cs
        enum_cls.__original__ = enum_cls
        enum_cls.__type__ = type_
        enum_cls.__size__ = type_.__size__
        enum_cls.__dynamic__ = type_.__dynamic__
        enum_cls.__alignment__ = type_.__alignment__

        _fix_alias_members(enum_cls)
        _fix_flag_operators(enum_cls)

        return enum_cls

    @overload
    def __getitem__(cls: type[_S], name: str) -> _S: ...

    @overload
    def __getitem__(cls: type[_S], name: int) -> type[Array[_S]]: ...

    def __getitem__(cls: type[_S], name: str | int) -> _S | type[Array[_S]]:
        if isinstance(name, str):
            return super().__getitem__(name)
        return MetaType.__getitem__(cls, name)

    __len__ = MetaType.__len__

    def __contains__(cls, value: Any) -> bool:
        # We used to let stdlib enum handle `__contains__``` but this commit is incompatible with our API:
        # https://github.com/python/cpython/commit/8a9aee71268c77867d3cc96d43cbbdcbe8c0e1e8
        if type(value) is cls or value in cls._value2member_map_:
            return True
        # E.g. a member of the same enum in a copied cstruct instance
        return isinstance(value, cls)

    def __instancecheck__(cls, instance: Any) -> bool:
        # A member of the same enum in a copied cstruct instance is an instance too.
        # This is slower than the default check, so code that runs often uses issubclass(type(x), ...) instead.
        return type.__instancecheck__(cls, instance) or (
            isinstance(type(instance), EnumMetaType)
            and type(instance).__original__ is getattr(cls, "__original__", None)
        )

    def _read(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> Self:
        return cls(cls.__type__._read(stream, context=context, endian=endian))

    def _read_array(
        cls, stream: BinaryIO, count: int, *, context: dict[str, Any] | None = None, endian: Endianness
    ) -> list[Self]:
        return list(map(cls, cls.__type__._read_array(stream, count, context=context, endian=endian)))

    def _read_0(cls, stream: BinaryIO, *, context: dict[str, Any] | None = None, endian: Endianness) -> list[Self]:
        return list(map(cls, cls.__type__._read_0(stream, context=context, endian=endian)))

    def _write(cls, stream: BinaryIO, data: Enum | int, *, endian: Endianness) -> int:
        # Enum members are integers, so the integer type writes them like plain integers
        return cls.__type__._write(stream, data, endian=endian)

    def _write_array(cls, stream: BinaryIO, array: list[Enum | int], *, endian: Endianness) -> int:
        return cls.__type__._write_array(stream, array, endian=endian)

    def _write_0(cls, stream: BinaryIO, array: list[Enum | int], *, endian: Endianness) -> int:
        return cls.__type__._write_0(stream, array, endian=endian)

    def cdef(cls) -> str:
        """Render this enum (or flag) back to its C-style definition.

        Returns:
            The C-style definition as a string.
        """
        keyword = "flag" if issubclass(cls, IntFlag) else "enum"
        underlying = cls.__type__.__name__
        title = f"{keyword} {cls.__name__} : {underlying}" if cls.__name__ else f"{keyword} : {underlying}"

        lines = [f"{title} {{"]
        for member_name, member in cls.__members__.items():
            value = hex(member.value) if keyword == "flag" else member.value
            lines.append(f"    {member_name} = {value},")
        lines.append("};")

        return "\n".join(lines)


def _fix_flag_operators(cls: type[Enum]) -> None:
    # Since Python 3.11, the standard library copies its Flag operators onto every new Flag class
    # Remove those copies, so that the (faster) operators of our Flag class are used
    for name in ("__and__", "__or__", "__xor__", "__rand__", "__ror__", "__rxor__"):
        if name in cls.__dict__:
            delattr(cls, name)


def _fix_alias_members(cls: type[Enum]) -> None:
    # Emulate aenum NoAlias behaviour
    # https://github.com/ethanfurman/aenum/blob/master/aenum/doc/aenum.rst
    if len(cls._member_names_) == len(cls._member_map_):
        return

    for name, member in cls._member_map_.items():
        if name != member.name:
            new_member = int.__new__(cls, member.value)
            new_member._name_ = name
            new_member._value_ = member.value

            type.__setattr__(cls, name, new_member)
            cls._member_names_.append(name)
            cls._member_map_[name] = new_member
            cls._value2member_map_[member.value] = new_member


class Enum(BaseType, IntEnum, metaclass=EnumMetaType):
    """Enum type supercharged with cstruct functionality.

    Enums are (mostly) compatible with the Python 3 standard library ``IntEnum`` with some notable differences:
        - Duplicate members are their own unique member instead of being an alias
        - Non-existing values are allowed and handled similarly to ``IntFlag``: ``<Enum: 0>``
        - Enum members are only considered equal if they belong to the same enum, also in a copied cstruct instance.
        - Members of a copied enum are instances of the original enum, but the copied enum isn't a subclass of it.

    Enums can be made using any integer type.

    Example:
        When using the default C-style parser, the following syntax is supported::

            enum <name> [: <type>] {
                <values>
            };

        For example, an enum that has A=1, B=5 and C=6 could be written like so::

            enum Test : uint16 {
                A, B=5, C
            };
    """

    if PY_311:

        def __repr__(self) -> str:
            # Use the IntFlag repr as a base since it handles unknown values the way we want it
            # I.e. <Color: 255> instead of <Color.None: 255>
            result = IntFlag.__repr__(self)
            if not self.__class__.__name__:
                # Deal with anonymous enums by stripping off the first bit
                # I.e. <.RED: 1> -> <RED: 1>
                result = f"<{result[2:]}"
            return result

        def __str__(self) -> str:
            # We differentiate with standard Python enums in that we use a more descriptive str representation
            # Standard Python enums just use the integer value as str, we use EnumName.ValueName
            # In case of anonymous enums, we just use the ValueName
            # In case of unknown members, we use the integer value (in combination with the EnumName if there is one)
            base = f"{self.__class__.__name__}." if self.__class__.__name__ else ""
            value = self.name if self.name is not None else str(self.value)
            return f"{base}{value}"

    else:

        def __repr__(self) -> str:
            name = self.__class__.__name__
            if self._name_ is not None:
                if name:
                    name += "."
                name += self._name_
            return f"<{name}: {self._value_!r}>"

        def __str__(self) -> str:
            base = f"{self.__class__.__name__}." if self.__class__.__name__ else ""
            value = self._name_ if self._name_ is not None else str(self._value_)
            return f"{base}{value}"

    def __eq__(self, other: int | Enum) -> bool:
        if issubclass(type(other), Enum):
            if other.__class__ is not self.__class__ and other.__original__ is not self.__original__:
                return False

            # Python <= 3.10 compatibility
            other = other._value_

        return self._value_ == other

    def __ne__(self, value: int | Enum) -> bool:
        return not self.__eq__(value)

    def __hash__(self) -> int:
        # The original enum instead of the class, so that a member of a copied enum has the same hash
        return hash((self.__original__, self._name_, self._value_))

    @classmethod
    def _missing_(cls, value: int) -> Self:
        # Emulate FlagBoundary.KEEP for enum (allow values other than the defined members)
        new_member = int.__new__(cls, value)
        new_member._name_ = None
        new_member._value_ = value
        return new_member
