from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, Any

from dissect.cstruct import compiler
from dissect.cstruct.exception import (
    DefinitionError,
    ExpressionParserError,
    LexerError,
    ParserError,
    ResolveError,
    UnknownIdentifierError,
)
from dissect.cstruct.expression import Expression
from dissect.cstruct.lexer import (
    CONDITIONAL_TYPES,
    IDENTIFIER_TYPES,
    NAME_TYPES,
    TYPE_QUALIFIERS,
    Lexer,
    TokenCursor,
    TokenType,
    format_error_context,
    join_tokens,
    parse_number,
    unescape,
)
from dissect.cstruct.types import BaseArray, BaseType, Enum, Field, Flag, Structure

if TYPE_CHECKING:
    from dissect.cstruct import cstruct
    from dissect.cstruct.lexer import Token
    from dissect.cstruct.types import BaseType


# A string or the name of a constant in the value of a define
_RE_DEFINE_STRING = re.compile(r"""\s*(?:([bB]?)(["'])((?:\\.|(?!\2)[^\\\n])*)\2|([^\W\d][\w.]*))""")


class Parser(TokenCursor):
    """Base class for definition parsers.

    Args:
        cs: An instance of cstruct.
    """

    def __init__(self, cs: cstruct):
        super().__init__()
        self.cs = cs

    def parse(self, data: str) -> None:
        """This function should parse definitions to cstruct types.

        Args:
            data: Data to parse definitions from.
        """
        raise NotImplementedError


def _join_line_continuations(string: str) -> str:
    # Join lines ending with backslash, and put the removed newlines after the joined line, so the lines after it keep
    # their line number, e.g. "#define A \\\n    1\nB" becomes "#define A     1\n\nB"
    return re.sub(r"(?m)^(?:.*\\\r?\n)+.*", lambda m: re.sub(r"\\\r?\n", "", m[0]) + "\n" * m[0].count("\n"), string)


class CStyleParser(Parser):
    """Recursive descent parser for C-like structure definitions.

    Args:
        cs: An instance of cstruct.
        compiled: Whether structs should be compiled or not.
        align: Whether to use aligned struct reads.
    """

    def __init__(self, cs: cstruct, compiled: bool = True, align: bool = False):
        super().__init__(cs)
        self.compiled = compiled
        self.align = align
        self._data = None
        self._lexer = None

        self._flags: list[str] = []
        self._conditional_stack: list[tuple[Token, bool]] = []

    def reset(self) -> None:
        """Reset the parser state for a new input."""
        self._reset_tokens([])
        self._flags = []
        self._conditional_stack = []

    def parse(self, data: str) -> None:
        """Parse C-like definitions from the input data."""
        self.reset()

        # A file can start with a byte order mark
        data = _join_line_continuations(data.removeprefix("\ufeff"))

        # Keep a reference for error messages
        self._data = data
        self._lexer = Lexer(data)
        self._reset_tokens(self._lexer.tokenize_branch())
        self._parse()

    def _error(self, msg: str, *, token: Token | None = None) -> ParserError:
        return ParserError(self._error_message(msg, token=token))

    def _located(self, error: DefinitionError, token: Token) -> DefinitionError:
        """Return the error with the line of the token, and keep its class."""
        return type(error)(self._error_message(str(error), token=token))

    def _error_message(self, msg: str, *, token: Token | None = None) -> str:
        """Return the message with the line of the token, the current token by default."""
        lineno = (token if token is not None else self._tokens[self._pos]).line
        if self._data is None:
            return f"line {lineno}: {msg}"

        content = format_error_context(self._data, lineno)
        return f"line {lineno}: {msg}\n{content}"

    def _expect_name(self, *types: TokenType) -> Token:
        """Consume and return the name of a definition, e.g. of a field.

        An identifier can have a dot for a field path in an expression, e.g. ``hdr.size``, but a name can't.
        """
        token = self._expect(*types)
        if "." in token.value:
            raise self._error(f"name {token.value!r} cannot contain a dot", token=token)
        return token

    def _handle_preprocessor(self) -> bool:
        """Handle preprocessor directives.

        Returns ``True`` if a directive was processed, indicating the caller should continue its loop.
        """
        token = self._current()

        if token.type in CONDITIONAL_TYPES:
            self._handle_conditional()
            return True

        if token.type == TokenType.PP_DEFINE:
            self._parse_define()
            return True

        if token.type == TokenType.PP_UNDEF:
            self._parse_undef()
            return True

        if token.type == TokenType.PP_INCLUDE:
            self._parse_include()
            return True

        return False

    def _parse(self) -> None:
        """Parse top-level definitions from the token stream."""
        while (token := self._current()).type != TokenType.EOF:
            if self._handle_preprocessor():
                continue

            if token.type == TokenType.PP_FLAGS:
                self._parse_config_flags()
            elif token.type == TokenType.TYPEDEF:
                self._parse_typedef()
            elif token.type in (TokenType.STRUCT, TokenType.UNION):
                type_ = self._parse_struct_or_union()

                # Skip variable declarations after struct/union definitions
                has_variable = self._at(*NAME_TYPES, TokenType.STAR)
                while has_variable:
                    _, _, bits = self._parse_field_name(type_)
                    if bits is not None:
                        raise self._error("variables cannot have bitfields")
                    self._parse_attributes()

                    has_variable = self._match(TokenType.COMMA)

                self._expect(TokenType.SEMICOLON)
            elif token.type in (TokenType.ENUM, TokenType.FLAG):
                self._parse_enum_or_flag()
                self._expect(TokenType.SEMICOLON)
            else:
                raise self._error(f"unexpected token {token.value!r}")

        if self._conditional_stack:
            raise self._error("unclosed conditional statement", token=self._conditional_stack[-1][0])

    # Preprocessor directives

    def _parse_define(self) -> None:
        """Parse a define directive and add the constant."""
        self._expect(TokenType.PP_DEFINE)

        name_token = self._expect_name(TokenType.IDENTIFIER)

        # If there's a value, it's emitted as a single raw STRING token
        value = ""
        if (token := self._current()).type == TokenType.STRING and token.line == name_token.line:
            value = self._take().value

        if value:
            # Adjacent strings and constants that are strings are concatenated like in C
            strings = []
            pos = 0
            if '"' in value or "'" in value:
                while pos < len(value) and (match := _RE_DEFINE_STRING.match(value, pos)):
                    is_bytes, _, string, name = match.groups()
                    if name is None:
                        try:
                            if is_bytes:
                                # E.g. b"é" is b"\xc3\xa9", the UTF-8 of é, like in C
                                strings.append(string.encode().decode("unicode_escape").encode("latin-1"))
                            else:
                                strings.append(unescape(string))
                        except UnicodeError as e:
                            # E.g. "C:\Users"
                            raise self._error(f"invalid string {value}: {e.reason}", token=token) from None
                    elif isinstance(constant := self.cs.consts.get(name), (str, bytes)):
                        strings.append(constant)
                    else:
                        break

                    pos = match.end()

            if strings and pos == len(value):
                try:
                    value = strings[0][:0].join(strings)
                except TypeError:
                    raise self._error("cannot concatenate strings and bytes", token=token) from None
            else:
                try:
                    # Lazy mode, try to evaluate as a Python literal first (for simple constants)
                    value = ast.literal_eval(value)
                except (ValueError, SyntaxError):
                    # Try to evaluate it as an expression in the context of current constants
                    if isinstance(value, str):
                        try:
                            value = Expression(value).evaluate(self.cs)
                        except (LexerError, ExpressionParserError, ResolveError):
                            # If evaluation fails, just keep it as a string (e.g. for macro-like constants, or sizeof of
                            # a type that is defined later)
                            pass
                        except (ArithmeticError, ValueError) as e:
                            # E.g. a division by zero or sizeof of a type with a dynamic size
                            raise self._error(str(e), token=token) from None

        self.cs.add_const(name_token.value, value)

    def _parse_undef(self) -> None:
        """Parse an undef directive and remove the constant."""
        self._expect(TokenType.PP_UNDEF)

        name_token = self._expect(TokenType.IDENTIFIER)
        try:
            self.cs.del_const(name_token.value)
        except KeyError:
            raise self._error(f"constant {name_token.value!r} not defined", token=name_token) from None

    def _parse_include(self) -> None:
        """Parse an include directive and add the included file to the includes list."""
        self._expect(TokenType.PP_INCLUDE)
        self.cs.includes.append(self._expect(TokenType.STRING).value)

    def _parse_config_flags(self) -> None:
        """Parse configuration flags from a directive like ``#[flag1, flag2, ...]``."""
        self._flags.extend(flag.strip() for flag in self._expect(TokenType.PP_FLAGS).value.split(","))

    def _handle_conditional(self) -> None:
        """Handle conditional directives: ``#ifdef``, ``#ifndef``, ``#else``, ``#endif``."""
        token = self._take()

        if token.type in (TokenType.PP_IFDEF, TokenType.PP_IFNDEF):
            is_defined = self._expect(TokenType.IDENTIFIER).value in self.cs.consts
            self._conditional_stack.append((token, is_defined == (token.type == TokenType.PP_IFDEF)))

        elif not self._conditional_stack:
            raise self._error(f"#{token.value} without matching #ifdef/#ifndef", token=token)

        elif token.type == TokenType.PP_ELSE:
            start_token, is_active = self._conditional_stack[-1]
            self._conditional_stack[-1] = (start_token, not is_active)

        else:
            self._conditional_stack.pop()

        # The branch around this conditional is active, otherwise the whole conditional is skipped
        if self._conditional_stack and not self._conditional_stack[-1][1]:
            self._lexer.skip_branch()
        self._lexer.tokenize_branch()

    # Type definitions

    def _parse_typedef(self) -> None:
        """Parse a typedef definition."""
        self._expect(TokenType.TYPEDEF)

        base_type = self._parse_type_spec()
        type_attrs = self._parse_attributes()

        # Parse one or more typedef names with modifiers (pointers, arrays)
        while self._at(*NAME_TYPES, TokenType.STAR):
            start_token = self._current()
            type_, name, bits = self._parse_field_name(base_type)
            if bits is not None:
                raise self._error("typedefs cannot have bitfields")
            attrs = type_attrs | self._parse_attributes()
            # In C, this aligns the type but doesn't change its size
            if attrs.get("__alignment__", 1) > (type_.__alignment__ or 1):
                raise self._error("the name of a typedef cannot be aligned", token=start_token)

            # For convenience, we assign the typedef name to anonymous structs/unions
            # Only a name without a pointer or array is the struct itself, e.g. A in `typedef struct { ... } *PA, A;`
            if type_ is base_type and issubclass(base_type, Structure) and base_type.__anonymous__:
                base_type.__anonymous__ = False
                base_type.__name__ = name
                base_type.__qualname__ = name
            # And to anonymous enums/flags, with the first name without a pointer or array, e.g. Color in
            # `typedef enum { RED } *PColor, Color;`
            elif type_ is base_type and issubclass(base_type, (Enum, Flag)) and not base_type.__name__:
                base_type.__name__ = name
                base_type.__qualname__ = name

            try:
                self.cs.add_type(name, type_)
            except DefinitionError as e:
                raise self._located(e, start_token) from e

            if not self._match(TokenType.COMMA):
                break

        self._match(TokenType.SEMICOLON)

    def _parse_struct_or_union(self) -> type[Structure]:
        """Parse a struct or union definition.

        If ``register`` is ``True``, the struct will be registered with its name (which is required).
        Otherwise, the struct will not be registered and can only be used as an inline type for fields.
        """
        start_token = self._expect(TokenType.STRUCT, TokenType.UNION)
        # Attributes can be before the name or after the body
        attrs = self._parse_attributes()

        is_union = start_token.type == TokenType.UNION
        factory = self.cs._make_union if is_union else self.cs._make_struct

        type = None
        name = None

        if not self._at(TokenType.LBRACE):
            if not self._at(*NAME_TYPES):
                raise self._error("expected struct name or '{'", token=start_token)

            name = self._expect_name(*NAME_TYPES).value

            # struct name { ... }
            if self._at(TokenType.LBRACE):
                # Named struct/union, empty pre-register for self-referencing
                type = factory(name, [], align=self.align)
                if self.compiled and "nocompile" not in self._flags:
                    type = compiler.compile_structure(type)

                try:
                    self.cs.add_type(name, type)
                except DefinitionError as e:
                    raise self._located(e, start_token) from e
            else:
                # struct typename ... (type reference)
                return self._resolve(name, start_token)

        try:
            # Parse body
            self._expect(TokenType.LBRACE)
            fields = self._parse_field_list()
            self._expect(TokenType.RBRACE)
            attrs.update(self._parse_attributes())

            # The fields are checked when the type is built from all of them, e.g. for a duplicate name
            try:
                if type is None:
                    is_anonymous = name is None
                    name = name or self.cs._next_anonymous()

                    type = factory(name, [], align=self.align, anonymous=is_anonymous)
                    if self.compiled and "nocompile" not in self._flags:
                        type = compiler.compile_structure(type)

                for attr, value in attrs.items():
                    setattr(type, attr, value)

                type.__fields__.extend(fields)
                type.commit()
            except DefinitionError as e:
                raise self._located(e, start_token) from e
        except Exception:
            # Don't leave a structure without its fields registered
            if name in self.cs.types:
                del self.cs.types[name]
                self.cs._del_attr(name)
            raise

        self._flags.clear()
        return type

    def _parse_attributes(self) -> dict[str, Any]:
        """Parse the attributes of a structure, e.g. ``__attribute__((packed, aligned(8)))``.

        Returns the attributes to set on the structure class. Other attributes, e.g. ``unused``, are ignored.
        """
        attrs = {}
        while self._match(TokenType.ATTRIBUTE):
            self._expect(TokenType.LPAREN)
            self._expect(TokenType.LPAREN)

            while not self._match(TokenType.RPAREN):
                token = self._expect(TokenType.IDENTIFIER)
                tokens = []
                if self._match(TokenType.LPAREN):
                    tokens = self._collect_until(TokenType.RPAREN)
                    self._expect(TokenType.RPAREN)

                # The names can have underscores around them, e.g. __packed__
                name = token.value.strip("_")
                if name == "packed":
                    attrs["__packed__"] = True
                elif name == "aligned" and self.align:
                    # Without a value it's the largest alignment of the platform, which is 16 on most
                    alignment = self._evaluate(tokens) if tokens else 16
                    if alignment <= 0 or alignment & (alignment - 1):
                        raise self._error(f"alignment {alignment} is not a power of two", token=token)
                    attrs["__alignment__"] = alignment

                self._match(TokenType.COMMA)

            self._expect(TokenType.RPAREN)

        return attrs

    def _parse_enum_or_flag(self) -> type[Enum | Flag]:
        """Parse an enum or flag definition, or a reference to one, e.g. ``enum name``."""
        start_token = self._expect(TokenType.ENUM, TokenType.FLAG)

        is_flag = start_token.type == TokenType.FLAG

        if is_flag and (
            self._at(TokenType.STAR)
            or self._peek().type in (TokenType.SEMICOLON, TokenType.COMMA, TokenType.LBRACKET, TokenType.ATTRIBUTE)
            or (self._peek().type == TokenType.COLON and self._peek(2).type == TokenType.NUMBER)
        ):
            # Only the name of a field follows, so this is a type that is named flag, e.g. `typedef int flag;`
            return self._resolve(start_token.value, start_token)

        name = None
        if self._at(*NAME_TYPES):
            name = self._expect_name(*NAME_TYPES).value

            if not self._at(TokenType.LBRACE, TokenType.COLON):
                # enum name ... (type reference)
                return self._resolve(name, start_token)

        # Optional base type
        base_type_str = "uint32"
        if self._match(TokenType.COLON):
            parts = []
            while (token := self._match(TokenType.IDENTIFIER)) is not None:
                parts.append(token.value)
            base_type_str = " ".join(parts)

        base_type = self._resolve(base_type_str, start_token)

        self._expect(TokenType.LBRACE)

        next_value = 1 if is_flag else 0
        values: dict[str, int] = {}

        while not self._at(TokenType.RBRACE):
            if self._handle_preprocessor():
                continue
            self._assert_not_eof()

            # For historical reasons, we allow enum/flag member names to start with a digit
            # E.g. `32BIT`, which the lexer gives as a number
            member_name = self._expect_name(TokenType.NUMBER, *NAME_TYPES).value

            if self._match(TokenType.EQUALS):
                # A directive also ends the value, e.g. #endif after the last member without a comma
                if not (tokens := self._collect_until(TokenType.COMMA, TokenType.RBRACE)):
                    raise self._error("expected an expression")

                value = self._evaluate(tokens, values)
            else:
                value = next_value

            if is_flag:
                high_bit = value.bit_length() - 1
                next_value = 2 ** (high_bit + 1)
            else:
                next_value = value + 1

            values[member_name] = value
            self._match(TokenType.COMMA)  # optional trailing comma

        if not values:
            raise self._error("expected at least one member")
        self._expect(TokenType.RBRACE)

        if "__packed__" in self._parse_attributes():
            # In C, this gives the enum the smallest type that fits its members
            raise self._error("a packed enum is unsupported, use e.g. 'enum name : uint8' instead", token=start_token)

        factory = self.cs._make_flag if is_flag else self.cs._make_enum
        try:
            type_ = factory(name or "", base_type, values)

            if name is not None:
                # Register the enum/flag type if it has a name
                self.cs.add_type(type_.__name__, type_)
            else:
                # Like in C, the members of an anonymous enum/flag are constants, also in a typedef or a field,
                # e.g. RED for `typedef enum { RED } Color;`
                for k, v in type_.__members__.items():
                    self.cs.add_const(k, v)
        except DefinitionError as e:
            raise self._located(e, start_token) from e

        return type_

    # Field parsing

    def _parse_field_list(self) -> list[Field]:
        """Parse a list of fields inside a struct/union body until the closing brace."""
        fields: list[Field] = []
        # The names of the fields, without a value because that isn't known until the structure is read
        names: dict[str, None] = {}

        while not self._at(TokenType.RBRACE):
            if self._handle_preprocessor():
                continue
            self._assert_not_eof()

            base_type = self._parse_type_spec()
            type_attrs = self._parse_attributes()

            # Handle the case where a semicolon follows immediately
            has_name = True
            if self._at(TokenType.SEMICOLON):
                if issubclass(base_type, Structure):
                    # Anonymous struct/union
                    fields.append(Field(None, base_type, None))
                    has_name = False
                elif self._previous().type == TokenType.RBRACE:
                    # Like in C, only defining an enum/flag doesn't add a field, e.g. `enum name { A };`
                    has_name = False

            # Handle multiple fields declared in the same line, e.g., `int x, y, z;` or `struct { ... } a, b;`
            # Each name starts from the base type, e.g. b is a char * in `char *a, *b;`, not a char **
            while has_name:
                start_token = self._current()
                type_, name, bits = self._parse_field_name(base_type, names)
                attrs = type_attrs | self._parse_attributes()

                alignment = type_.__alignment__ or 1
                if self.align and (
                    attrs.get("__alignment__", 1) > alignment or ("__packed__" in attrs and alignment > 1)
                ):
                    raise self._error(f"changing the alignment of field {name!r} is unsupported", token=start_token)

                fields.append(Field(name, type_, bits))
                names[name] = None

                has_name = self._match(TokenType.COMMA)

            self._expect(TokenType.SEMICOLON)

        return fields

    def _parse_field_name(
        self, base_type: type[BaseType], fields: dict[str, None] | None = None
    ) -> tuple[type[BaseType], str, int | None]:
        """Parses ``'*'* IDENTIFIER ('[' expr? ']')* (':' NUMBER)?``.

        ``fields`` has the names of the fields before this one, which an array size can refer to.
        """
        type_ = base_type

        # Pointer stars
        while self._match(TokenType.STAR):
            type_ = self.cs._make_pointer(type_)
            # E.g. `char * const name`
            self._skip_qualifiers()

        # Field name
        name = self._expect_name(*IDENTIFIER_TYPES).value

        # Array dimensions
        type_ = self._parse_array_dimensions(type_, fields)

        # Bitfield
        bits = None
        if self._match(TokenType.COLON):
            token = self._expect(TokenType.NUMBER)
            try:
                bits = parse_number(token.value)
            except ValueError:
                # E.g. 1.5
                raise self._error(f"expected an integer bit field width, got {token.value}", token=token) from None

        return type_, name.strip(), bits

    def _parse_array_dimensions(self, base_type: type[BaseType], fields: dict[str, None] | None) -> type[BaseType]:
        """Parse array dimensions following a field name, e.g., ``field[10][20]``."""
        start_token = self._current()
        dimensions: list[int | Expression] = []

        while self._match(TokenType.LBRACKET):
            tokens = self._collect_until(TokenType.RBRACKET)
            self._expect(TokenType.RBRACKET)

            count = None
            if tokens:
                try:
                    count = Expression(join_tokens(tokens))
                    # A field takes precedence over a constant or type with the same name, e.g. n in
                    # `#define n 3` and `struct { uint8 n; char d[n]; }`
                    count = count.evaluate(self.cs, fields)
                except UnknownIdentifierError:
                    # The size refers to a field, so it's evaluated when reading the structure
                    pass
                except ResolveError as e:
                    # E.g. sizeof of an unknown type
                    raise self._located(e, tokens[0]) from e
                except (ExpressionParserError, ArithmeticError, ValueError) as e:
                    raise self._error(str(e), token=tokens[0]) from None

            dimensions.append(count)

        type_ = base_type
        for count in reversed(dimensions):
            if issubclass(type_, BaseArray) and count is None:
                raise self._error("Depth required for multi-dimensional array", token=start_token)

            try:
                type_ = self.cs._make_array(type_, count)
            except DefinitionError as e:
                raise self._located(e, start_token) from e

        return type_

    def _evaluate(self, tokens: list[Token], context: dict[str, int] | None = None) -> int:
        """Evaluate a constant expression."""
        try:
            return Expression(join_tokens(tokens)).evaluate(self.cs, context)
        except ResolveError as e:
            # E.g. sizeof of an unknown type
            raise self._located(e, tokens[0]) from e
        except (ExpressionParserError, ArithmeticError, ValueError) as e:
            raise self._error(str(e), token=tokens[0]) from None

    # Type resolution

    def _resolve(self, name: str, token: Token) -> type[BaseType]:
        """Resolve a type name. The token is the one to show in an error."""
        try:
            return self.cs.resolve(name)
        except ResolveError as e:
            raise self._located(e, token) from e

    def _skip_qualifiers(self) -> bool:
        """Skip ``const`` and ``volatile``. Returns ``True`` if anything was skipped.

        A word that nothing but a delimiter follows is a name, e.g. ``uint8 const;``.
        """
        skipped = False
        follow = (*NAME_TYPES, TokenType.STAR, TokenType.STRUCT, TokenType.UNION, TokenType.ENUM)

        while (
            self._at(TokenType.IDENTIFIER) and self._current().value in TYPE_QUALIFIERS and self._peek(1).type in follow
        ):
            self._take()
            skipped = True

        return skipped

    def _parse_type_spec(self) -> type[BaseType]:
        """Parse a type specifier with its qualifiers, e.g. ``const unsigned char`` or ``struct name const``."""
        self._skip_qualifiers()
        type_ = self._parse_unqualified_type_spec()
        self._skip_qualifiers()
        return type_

    def _parse_unqualified_type_spec(self) -> type[BaseType]:
        """Parse a type specifier, handling multi-word types like ``unsigned long long``.

        Uses lookahead to disambiguate type words from field names: if the next identifier is followed by a
        field delimiter (any of ``;[:,}``) it is the field name, not part of the type — unless the current accumulated
        parts don't form a valid type yet.
        """
        first = self._current()

        # Handle struct/union/enum/flag inline definitions as type specifiers
        if first.type in (TokenType.STRUCT, TokenType.UNION):
            return self._parse_struct_or_union()

        if first.type in (TokenType.ENUM, TokenType.FLAG):
            return self._parse_enum_or_flag()

        # Otherwise, accumulate identifiers for the type specifier until we hit a non-identifier or a field delimiter
        parts = [self._expect(TokenType.IDENTIFIER).value]

        while self._at(TokenType.IDENTIFIER):
            # E.g. `unsigned const int`
            if self._skip_qualifiers():
                continue

            next_after = self._peek(1)

            if next_after.type in (
                TokenType.SEMICOLON,
                TokenType.LBRACKET,
                TokenType.COLON,
                TokenType.COMMA,
                TokenType.RBRACE,
                TokenType.ATTRIBUTE,
            ):
                # This identifier is followed by a field delimiter, it should be the field name,
                # UNLESS the current parts don't form a valid type yet.
                if " ".join(parts) in self.cs.types:
                    break

                # Current parts don't resolve, consume and hope this completes the type name
                # (will error on resolve if not).
                parts.append(self._take().value)
            elif next_after.type == TokenType.STAR:
                # Field name starts with * (pointer). This identifier is the last type word, consume it and then stop.
                parts.append(self._take().value)
                break
            elif next_after.type in NAME_TYPES:
                # More identifiers follow, consume this one as part of the type.
                parts.append(self._take().value)
            else:
                break

        return self._resolve(" ".join(parts), first)
