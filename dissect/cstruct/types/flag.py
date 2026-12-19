from __future__ import annotations

import operator
from enum import Flag as _StdFlag
from enum import IntFlag
from typing import TYPE_CHECKING

from dissect.cstruct.types.base import BaseType
from dissect.cstruct.types.enum import PY_311, EnumMetaType

if TYPE_CHECKING:
    from collections.abc import Callable


def _operator(op: Callable[[int, int], int], fallback: Callable[[Flag, int], Flag]) -> Callable[[Flag, int], Flag]:
    """Create a flag operator with a fast path for integers and members of the same flag."""

    def method(self: Flag, other: int | Flag) -> Flag:
        if type(other) is self.__class__:
            value = op(self._value_, other._value_)
        elif isinstance(other, int) and not isinstance(other, _StdFlag):
            value = op(self._value_, other)
        elif issubclass(type(other), Flag) and other.__original__ is self.__original__:
            # E.g. a member of the same flag in a copied cstruct instance
            value = op(self._value_, other._value_)
        else:
            return fallback(self, other)

        if (member := self.__class__._value2member_map_.get(value)) is not None:
            return member
        return self.__class__(value)

    return method


class Flag(BaseType, IntFlag, metaclass=EnumMetaType):
    """Flag type supercharged with cstruct functionality.

    Flags are (mostly) compatible with the Python 3 standard library ``IntFlag`` with some notable differences:
        - Flag members are only considered equal if they belong to the same flag, also in a copied cstruct instance.
        - Members of a copied flag are instances of the original flag, but the copied flag isn't a subclass of it.

    Flags can be made using any integer type.

    Example:
        When using the default C-style parser, the following syntax is supported::

            flag <name> [: <type>] {
                <values>
            };

        For example, a flag that has A=1, B=4 and C=8 could be written like so::

            flag Test : uint16 {
                A, B=4, C
            };
    """

    def __repr__(self) -> str:
        result = super().__repr__()
        if not self.__class__.__name__:
            # Deal with anonymous flags by stripping off the first bit
            # I.e. <.RED: 1> -> <RED: 1>
            result = f"<{result[2:]}"
        return result

    if PY_311:

        def __str__(self) -> str:
            # We differentiate with standard Python flags in that we use a more descriptive str representation
            # Standard Python flags just use the integer value as str, we use FlagName.ValueName
            # In case of anonymous flags, we just use the ValueName
            base = f"{self.__class__.__name__}." if self.__class__.__name__ else ""
            return f"{base}{self.name}"

    else:

        def __str__(self) -> str:
            result = IntFlag.__str__(self)
            if not self.__class__.__name__:
                # Deal with anonymous flags
                # I.e. .RED -> RED
                result = result[1:]
            return result

    def __eq__(self, other: int | Flag) -> bool:
        if issubclass(type(other), Flag):
            if other.__class__ is not self.__class__ and other.__original__ is not self.__original__:
                return False

            # Python <= 3.10 compatibility
            other = other._value_

        return self._value_ == other

    def __ne__(self, value: int | Flag) -> bool:
        return not self.__eq__(value)

    def __hash__(self) -> int:
        # The original flag instead of the class, so that a member of a copied flag has the same hash
        return hash((self.__original__, self._name_, self._value_))

    def __contains__(self, other: Flag) -> bool:
        # Faster than the standard library, which checks a member of a copied flag with the slower isinstance()
        if other.__class__ is self.__class__ or (
            issubclass(type(other), Flag) and other.__original__ is self.__original__
        ):
            return other._value_ & self._value_ == other._value_
        return IntFlag.__contains__(self, other)

    # Faster implementations of the standard library Flag operators
    __and__ = _operator(operator.and_, IntFlag.__and__)
    __or__ = _operator(operator.or_, IntFlag.__or__)
    __xor__ = _operator(operator.xor, IntFlag.__xor__)

    __rand__ = __and__
    __ror__ = __or__
    __rxor__ = __xor__
