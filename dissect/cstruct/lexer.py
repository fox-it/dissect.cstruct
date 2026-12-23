from __future__ import annotations

import enum
import re
from typing import TYPE_CHECKING

from dissect.cstruct.exception import LexerError

if TYPE_CHECKING:
    from collections.abc import Callable


class TokenType(enum.Enum):
    # Identifiers & literals
    IDENTIFIER = "IDENTIFIER"
    NUMBER = "NUMBER"
    STRING = "STRING"
    BYTES = "BYTES"

    # Punctuation
    LBRACE = "{"
    RBRACE = "}"
    LBRACKET = "["
    RBRACKET = "]"
    LPAREN = "("
    RPAREN = ")"
    SEMICOLON = ";"
    COMMA = ","
    COLON = ":"
    QUESTION = "?"
    STAR = "*"
    EQUALS = "="

    # Keywords
    STRUCT = "STRUCT"
    UNION = "UNION"
    ENUM = "ENUM"
    TYPEDEF = "TYPEDEF"
    SIZEOF = "SIZEOF"
    OFFSETOF = "OFFSETOF"

    # Operators
    PLUS = "+"
    MINUS = "-"
    UNARY_MINUS = "-u"
    SLASH = "/"
    PERCENT = "%"
    AMPERSAND = "&"
    PIPE = "|"
    CARET = "^"
    TILDE = "~"
    LSHIFT = "<<"
    RSHIFT = ">>"

    # Preprocessor
    PP_DEFINE = "PP_DEFINE"
    PP_UNDEF = "PP_UNDEF"
    PP_IFDEF = "PP_IFDEF"
    PP_IFNDEF = "PP_IFNDEF"
    PP_ELSE = "PP_ELSE"
    PP_ENDIF = "PP_ENDIF"
    PP_INCLUDE = "PP_INCLUDE"
    PP_FLAGS = "PP_FLAGS"

    # Special
    EOF = "EOF"


class Token:
    __slots__ = ("column", "line", "type", "value")

    def __init__(self, type: TokenType, value: str, line: int, column: int = 0):
        self.type = type
        self.value = value
        self.line = line
        self.column = column

    def __repr__(self) -> str:
        return f"<Token.{self.type.name} value={self.value!r} line={self.line}>"


_PP_KEYWORDS = {
    "define": TokenType.PP_DEFINE,
    "undef": TokenType.PP_UNDEF,
    "ifdef": TokenType.PP_IFDEF,
    "ifndef": TokenType.PP_IFNDEF,
    "else": TokenType.PP_ELSE,
    "endif": TokenType.PP_ENDIF,
    "include": TokenType.PP_INCLUDE,
}
PREPROCESSOR_TYPES = tuple(_PP_KEYWORDS.values())
CONDITIONAL_TYPES = (TokenType.PP_IFDEF, TokenType.PP_IFNDEF, TokenType.PP_ELSE, TokenType.PP_ENDIF)

_C_KEYWORDS = {
    "sizeof": TokenType.SIZEOF,
    "offsetof": TokenType.OFFSETOF,
    "struct": TokenType.STRUCT,
    "union": TokenType.UNION,
    "enum": TokenType.ENUM,
    "typedef": TokenType.TYPEDEF,
}

_SINGLE_CHARS = {
    "{": TokenType.LBRACE,
    "}": TokenType.RBRACE,
    "[": TokenType.LBRACKET,
    "]": TokenType.RBRACKET,
    "(": TokenType.LPAREN,
    ")": TokenType.RPAREN,
    ";": TokenType.SEMICOLON,
    ",": TokenType.COMMA,
    ":": TokenType.COLON,
    "?": TokenType.QUESTION,
    "*": TokenType.STAR,
    "=": TokenType.EQUALS,
    "+": TokenType.PLUS,
    "-": TokenType.MINUS,
    "/": TokenType.SLASH,
    "%": TokenType.PERCENT,
    "&": TokenType.AMPERSAND,
    "|": TokenType.PIPE,
    "^": TokenType.CARET,
    "~": TokenType.TILDE,
}

# Like in C, a name can have letters of any language, e.g. café, so it matches every letter that str.isalpha() matches
_RE_IDENTIFIER = re.compile(r"[^\W\d][\w.]*")
_RE_WHITESPACE = re.compile(r"[ \t\r\n\f\v]+")
_RE_STRING = re.compile(r"""(["'])(?:\\.|(?!\1)[^\\\n])*\1""")
_COMMENT = r"/\*(?:[^*]|\*(?!/))*\*/"
# A conditional directive at the start of a line, or a comment or string, which can hold the text of one
_RE_CONDITIONAL = re.compile(
    rf"""
    ^(?:[ \t\f\v]|{_COMMENT})*\#(?:[ \t\f\v]|{_COMMENT})*(?P<directive>if|ifdef|ifndef|elif|else|endif)\b
    | {_COMMENT}
    | (?P<unterminated>/\*)
    | //.*
    | (["'])(?:\\.|(?!\3)[^\\\n])*\3
    """,
    re.MULTILINE | re.VERBOSE,
)

# A tuple, so that an error lists them in the same order every time
IDENTIFIER_TYPES = (TokenType.IDENTIFIER, *_C_KEYWORDS.values())


def tokenize(data: str) -> list[Token]:
    """Convenience function to tokenize input data."""
    return Lexer(data).tokenize()


def format_error_context(data: str, lineno: int, window: int = 1) -> str:
    """Format a snippet of the input data around a given line number for error messages."""
    start = max(0, lineno - window - 2)
    context = re.split(r"\r?\n", data)[start:lineno]
    no_len = len(str(lineno)) + 2
    return "\n".join(f"{start + i + 1:>{no_len}}: {line}" for i, line in enumerate(context))


def unescape(string: str) -> str:
    """Replace the escape sequences in a string, and keep other characters, e.g. "é" stays "é"."""
    return string.encode("latin-1", "backslashreplace").decode("unicode_escape")


def join_tokens(tokens: list[Token]) -> str:
    """Join the values of the tokens with spaces, e.g. to evaluate them as an expression."""
    return " ".join(token.value for token in tokens)


class Lexer:
    """Lexer compatible with C-like syntax for struct definitions and preprocessor directives."""

    def __init__(self, data: str):
        self.data = data
        self._pos = 0
        self._line = 1
        self._column = 1
        self._tokens: list[Token] = []

    def reset(self) -> None:
        """Reset the lexer state for a new input."""
        self._pos = 0
        self._line = 1
        self._column = 1
        self._tokens = []

    @property
    def eof(self) -> bool:
        """Whether the end of the input has been reached."""
        return self._pos >= len(self.data)

    def _assert_not_eof(self) -> None:
        """Raise an error if EOF is reached."""
        if self.eof:
            raise self._error("unexpected end of input")

    def _current(self) -> str:
        """Return the current character without consuming it. Raises an error if EOF is reached."""
        self._assert_not_eof()
        return self.data[self._pos]

    def _get(self, start: int, end: int | None = None) -> str:
        """Get a slice of the input data from ``start`` to ``end``."""
        if end is not None:
            return self.data[start:end]
        return self.data[start]

    def _peek(self, offset: int = 1) -> str | None:
        """Peek at the character at the given offset without consuming it. Returns ``None`` if EOF is reached."""
        return None if (idx := self._pos + offset) >= len(self.data) else self._get(idx)

    def _take(self, num: int = 1) -> str:
        """Consume and return the next ``num`` characters, updating line and column counters."""
        end = self._pos + num
        if end > len(self.data):
            self._pos = len(self.data)
            self._assert_not_eof()

        if num == 1:
            result = self.data[self._pos]
            self._pos = end
            if result == "\n":
                self._line += 1
                self._column = 1
            else:
                self._column += 1
            return result

        result = self.data[self._pos : end]
        self._pos = end

        if num_newlines := result.count("\n"):
            self._line += num_newlines
            self._column = len(result) - result.rfind("\n")
        else:
            self._column += num

        return result

    def _expect(self, *chars: str) -> str:
        """Consume the expected characters or raise an error."""
        if self._current() not in chars:
            actual = "end of input" if self.eof else repr(self._current())
            expected = " or ".join(repr(c) for c in chars)
            raise self._error(f"expected {expected}, got {actual}")

        return self._take()

    def _error(self, msg: str, *, lineno: int | None = None) -> LexerError:
        lineno = lineno if lineno is not None else self._line
        content = format_error_context(self.data, lineno)
        return LexerError(f"line {lineno}: {msg}\n{content}")

    def _emit(self, type: TokenType, value: str, line: int, column: int = 0) -> None:
        """Emit a token with the given type and value at the specified line and column."""
        self._tokens.append(Token(type, value, line, column))

    def _read_conditional(
        self, condition: str | Callable[[str], bool], *, or_eof: bool = True, invert: bool = False
    ) -> str:
        """Read while or until the current character matches the condition.

        Args:
            condition: A function that returns ``True`` to stop.
            or_eof: If True, also stop if EOF is reached. If False, EOF will not stop the read and will raise an error.
            invert: If True, invert the condition (i.e. read while it matches instead of until it matches).
        """
        start = self._pos
        while True:
            if self.eof:
                if not or_eof:
                    self._assert_not_eof()
                break

            ch = self.data[self._pos]
            if isinstance(condition, str):
                if (ch in condition) != invert:
                    break
            else:
                if condition(ch) != invert:
                    break

            self._pos += 1

        end = self._pos
        self._pos = start
        return self._take(end - start)

    def _read_until(self, condition: str | Callable[[str], bool], *, or_eof: bool = True) -> str:
        """Read until the current character matches the condition.

        Args:
            condition: Characters to match, or a function that returns ``True`` to stop.
            or_eof: If True, also stop if EOF is reached. If False, EOF will not stop the read and will raise an error.
        """
        return self._read_conditional(condition, or_eof=or_eof)

    def _read_while(self, condition: str | Callable[[str], bool], *, or_eof: bool = True) -> str:
        """Read while the current character matches the condition.

        Args:
            condition: Characters to match, or a function that returns ``True`` to continue.
            or_eof: If True, also stop if EOF is reached. If False, EOF will not stop the read and will raise an error.
        """
        return self._read_conditional(condition, or_eof=or_eof, invert=True)

    def _skip_whitespace(self) -> None:
        """Skip whitespace characters."""
        if match := _RE_WHITESPACE.match(self.data, self._pos):
            self._take(match.end() - self._pos)

    def _skip_comment(self) -> None:
        """Skip a comment starting at the current position, if present."""
        if self._current() == "/":
            peek = self._peek()

            if peek == "*":
                self._take(2)  # Consume /*
                end = self.data.find("*/", self._pos)
                if end == -1:
                    raise self._error("unterminated comment")

                self._take(end - self._pos + 2)

            elif peek == "/":
                self._take(2)  # Consume //
                end = self.data.find("\n", self._pos)
                if end != -1:
                    self._take(end - self._pos)
                else:
                    self._take(len(self.data) - self._pos)

    def _skip_whitespace_and_comments(self) -> None:
        """Skip whitespace and comments."""
        while True:
            start_pos = self._pos
            self._skip_whitespace()
            if self.eof:
                break
            self._skip_comment()
            if self.eof or self._pos == start_pos:
                break

    def _read_identifier(self) -> str:
        """Read an identifier starting with a letter or underscore, followed by letters, digits, or underscores."""
        if match := _RE_IDENTIFIER.match(self.data, self._pos):
            return self._take(match.end() - self._pos)
        return ""

    def _read_number(self) -> str:
        """Read a numeric literal, supporting decimal, hex (0x), octal (0, 0o), binary (0b), and C-style suffixes."""
        start = self._pos
        is_float = False

        if self._current() == "0" and self._peek() in ("x", "X", "b", "B", "o", "O"):
            self._expect("0")  # Consume leading 0
            suffix = self._take().lower()

            if suffix == "x" and not self._read_while("0123456789abcdefABCDEF"):
                raise self._error("invalid hexadecimal literal")

            if suffix == "b" and not self._read_while("01"):
                raise self._error("invalid binary literal")

            if suffix == "o" and not self._read_while("01234567"):
                raise self._error("invalid octal literal")

        else:
            # Consume decimal/octal digits
            self._read_while("0123456789")

            # Decimal point for float literals
            if self._peek(0) == ".":
                is_float = True
                self._take()
                self._read_while("0123456789")

        raw = self._get(start, self._pos)

        if not is_float:
            # Strip C-style suffixes (ULL, ull, ul, u, l, ll, etc.)
            self._read_while("uUlL")

        # Like a C preprocessing number, letters after the digits are part of it, e.g. 32BIT or 2LAYER, which only an
        # enum member name can be
        if self._read_while(lambda ch: ch.isalnum() or ch in "_."):
            return self._get(start, self._pos)

        # Convert octal: leading 0 without 0x/0b → insert 'o'
        if not is_float and len(raw) > 1 and raw[0] == "0" and raw[1].lower() not in ("x", "b", "o"):
            if raw[1] not in "01234567":
                raise self._error("invalid octal literal")
            raw = raw[0] + "o" + raw[1:]

        return raw

    def _read_string(self) -> str:
        """Read a string or character constant, including its quotes. Like in C, it can't continue on the next line."""
        if not (match := _RE_STRING.match(self.data, self._pos)):
            raise self._error("unterminated string literal")
        return self._take(match.end() - self._pos)

    def _read_character(self) -> str:
        """Read a character constant as the number that it is in C, e.g. ``'A'`` is 65."""
        literal = self._read_string()
        try:
            return str(ord(unescape(literal[1:-1])))
        except (TypeError, UnicodeError):
            raise self._error(f"invalid character constant {literal}") from None

    def _read_define_value(self) -> str:
        """Read the value of a ``#define`` up to the end of the line."""
        value = []

        while not self.eof and (ch := self._current()) != "\n":
            if ch == "/" and self._peek() in ("/", "*"):
                self._skip_comment()
                value.append(" ")
            elif ch in ('"', "'"):
                value.append(self._read_string())
            else:
                value.append(self._read_until("\n\"'/") or self._take())

        return "".join(value).strip()

    def _read_preprocessor(self) -> TokenType:
        """Read a preprocessor directive starting with ``#``, and return its type."""
        line = self._line
        col = self._column
        self._expect("#")  # Consume `#`

        # Check for `#[flags]`
        if self._current() == "[":
            self._expect("[")  # Consume `[`
            value = self._read_until("]")

            self._assert_not_eof()
            self._expect("]")  # Consume `]`

            self._emit(TokenType.PP_FLAGS, value, line, col)
            return TokenType.PP_FLAGS

        # Read the keyword after #
        self._skip_whitespace_and_comments()
        keyword = self._read_identifier()

        if (token_type := _PP_KEYWORDS.get(keyword)) is None:
            raise self._error(f"unknown preprocessor directive '#{keyword}'", lineno=line)

        self._emit(token_type, keyword, line, col)

        if token_type in (TokenType.PP_DEFINE, TokenType.PP_UNDEF, TokenType.PP_IFDEF, TokenType.PP_IFNDEF):
            self._skip_whitespace_and_comments()

            if not (name := self._read_identifier()):
                raise self._error(f"expected identifier after '#{keyword}'", lineno=line)
            self._emit(TokenType.IDENTIFIER, name, line)

            if token_type == TokenType.PP_DEFINE and (value := self._read_define_value()):
                self._emit(TokenType.STRING, value, line)

        elif token_type == TokenType.PP_INCLUDE:
            # Read include path — either "..." or <...>
            self._skip_whitespace_and_comments()

            ch = self._current()
            if ch == '"' or ch == "'":
                value = self._read_string()[1:-1]
            elif ch == "<":
                self._expect("<")  # Consume `<`
                value = self._read_until(">", or_eof=False)
                self._expect(">")  # Consume closing `>`
                value = f"<{value}>"
            else:
                raise self._error("expected include path after '#include'", lineno=line)

            self._emit(TokenType.STRING, value, line)

        return token_type

    def tokenize(self) -> list[Token]:
        """Tokenize the input data and return a list of tokens."""
        while not self._tokens or self._tokens[-1].type != TokenType.EOF:
            self.tokenize_branch()
        return self._tokens

    def skip_branch(self) -> None:
        """Skip to the directive that ends the current branch of a conditional, e.g. ``#else``.

        Like in C, a skipped branch can hold any text, so it isn't tokenized.
        """
        depth = 0
        end = len(self.data)
        for match in _RE_CONDITIONAL.finditer(self.data, self._pos):
            if match["unterminated"]:
                self._take(match.start() - self._pos)
                raise self._error("unterminated comment")

            directive = match["directive"]
            if directive in ("if", "ifdef", "ifndef"):
                depth += 1
            elif directive and depth == 0:
                end = match.start()
                break
            elif directive == "endif":
                depth -= 1

        self._take(end - self._pos)

    def tokenize_branch(self) -> list[Token]:
        """Tokenize up to and including the next conditional directive, or the end of the input.

        The next branch can be skipped with :meth:`skip_branch` before this method is called again. All calls add to
        the same list of tokens.
        """
        while not self.eof:
            self._skip_whitespace_and_comments()
            if self.eof:
                break

            ch = self._current()
            line = self._line
            col = self._column

            if ch == "#":
                # C-style preprocessor directive
                if self._read_preprocessor() in CONDITIONAL_TYPES:
                    return self._tokens

            elif ch == '"':
                self._emit(TokenType.STRING, self._read_string(), line, col)

            elif ch == "'":
                self._emit(TokenType.NUMBER, self._read_character(), line, col)

            elif ch in ("b", "B") and self._peek() in ("'", '"'):
                # Binary string literal like `b"..."` or `b'...'`
                self._take()  # Consume `b`
                self._emit(TokenType.BYTES, f"b{self._read_string()}", line, col)

            elif ch in "0123456789":
                self._emit(TokenType.NUMBER, self._read_number(), line, col)

            elif ch.isalpha() or ch == "_":
                ident = self._read_identifier()
                token_type = _C_KEYWORDS.get(ident, TokenType.IDENTIFIER)
                self._emit(token_type, ident, line, col)

            elif ch == "<" and self._peek() == "<":
                self._emit(TokenType.LSHIFT, self._take(2), line, col)

            elif ch == ">" and self._peek() == ">":
                self._emit(TokenType.RSHIFT, self._take(2), line, col)

            elif ch == "-" and (
                not self._tokens
                or self._tokens[-1].type
                not in (TokenType.IDENTIFIER, TokenType.NUMBER, TokenType.RPAREN, TokenType.RBRACKET)
            ):
                self._emit(TokenType.UNARY_MINUS, self._take(), line, col)

            elif ch in _SINGLE_CHARS:
                self._emit(_SINGLE_CHARS[ch], self._take(), line, col)

            else:
                raise self._error(f"unexpected character {ch!r}", lineno=line)

        self._emit(TokenType.EOF, "", self._line, self._column)
        return self._tokens


class TokenCursor:
    """Shared token cursor helpers for parsers using ``Token`` streams."""

    def __init__(self, tokens: list[Token] | None = None):
        self._tokens: list[Token] = tokens or []
        self._pos = 0

    def _reset_tokens(self, tokens: list[Token]) -> None:
        """Replace the current token stream and reset position."""
        self._tokens = tokens
        self._pos = 0

    def _assert_not_eof(self) -> None:
        """Raise an error if EOF is reached."""
        if self._tokens[self._pos].type == TokenType.EOF:
            raise self._error("unexpected end of input", token=self._tokens[self._pos])

    def _previous(self) -> Token:
        """Return the previous token without consuming it."""
        return self._tokens[self._pos - 1] if self._pos > 0 else Token(TokenType.EOF, "", 0)

    def _current(self) -> Token:
        """Return the current token without consuming it."""
        return self._tokens[self._pos]

    def _peek(self, offset: int = 1) -> Token:
        """Peek at a token at the given offset without consuming it. Returns EOF on overflow."""
        idx = self._pos + offset
        return self._tokens[-1] if idx >= len(self._tokens) else self._tokens[idx]

    def _take(self) -> Token:
        """Consume and return the current token."""
        token = self._current()
        if token.type != TokenType.EOF:
            self._pos += 1
        return token

    def _match(self, *types: TokenType) -> Token | None:
        """Consume and return the current token if it matches any of the given types, otherwise return ``None``."""
        if self._current().type in types:
            return self._take()
        return None

    def _at(self, *types: TokenType) -> bool:
        """Return whether the current token matches any of the given types."""
        return self._tokens[self._pos].type in types

    def _describe(self, token: Token) -> str:
        """Describe a token for an error message."""
        return "end of input" if token.type == TokenType.EOF else token.value

    def _expect(self, *types: TokenType) -> Token:
        """Consume and return the current token if it matches, otherwise raise an error."""
        token = self._current()
        if token.type not in types:
            expected = " or ".join(t.value for t in types)
            expected = f"one of {expected}" if len(types) > 1 else expected
            raise self._error(f"expected {expected}, got {self._describe(token)}")
        return self._take()

    def _collect_until(self, *terminators: TokenType) -> list[Token]:
        """Collect tokens until one of the terminators or a directive is reached, tracking nesting."""
        terminators_set = set(terminators)
        start = self._current()
        tokens: list[Token] = []
        depth = 0

        while (token := self._current()).type not in (TokenType.EOF, *PREPROCESSOR_TYPES):
            if depth == 0 and token.type in terminators_set:
                break

            if token.type in (TokenType.LPAREN, TokenType.LBRACKET):
                depth += 1
            elif token.type in (TokenType.RPAREN, TokenType.RBRACKET):
                depth -= 1
                if depth < 0:
                    raise self._error("unmatched closing bracket", token=token)

            tokens.append(token)
            self._pos += 1

        if depth > 0:
            raise self._error("unclosed opening bracket", token=start)

        return tokens

    def _error(self, msg: str, *, token: Token | None = None) -> Exception:
        """Subclasses should override to return an appropriate exception."""
        raise NotImplementedError
