from __future__ import annotations

import textwrap

import pytest

from dissect.cstruct.exception import LexerError
from dissect.cstruct.lexer import TokenType, tokenize


@pytest.mark.parametrize(
    ("src", "types", "values"),
    [
        # Whitespace
        ("", [], []),
        (" ", [], []),
        ("\t", [], []),
        ("\n", [], []),
        ("   \t\n  ", [], []),
        ("\f\v", [], []),
        # Numbers and symbols
        ("0", [TokenType.NUMBER], ["0"]),
        ("1234", [TokenType.NUMBER], ["1234"]),
        ("42u", [TokenType.NUMBER], ["42"]),
        ("42U", [TokenType.NUMBER], ["42"]),
        ("100l", [TokenType.NUMBER], ["100"]),
        ("100L", [TokenType.NUMBER], ["100"]),
        ("100ll", [TokenType.NUMBER], ["100"]),
        ("100ull", [TokenType.NUMBER], ["100"]),
        ("100ULL", [TokenType.NUMBER], ["100"]),
        ("0xff", [TokenType.NUMBER], ["0xff"]),
        ("0XFF", [TokenType.NUMBER], ["0XFF"]),
        ("0b1010", [TokenType.NUMBER], ["0b1010"]),
        ("0B1100", [TokenType.NUMBER], ["0B1100"]),
        ("0755", [TokenType.NUMBER], ["0o755"]),
        ("0o777", [TokenType.NUMBER], ["0o777"]),
        ("3.14", [TokenType.NUMBER], ["3.14"]),
        ("1.", [TokenType.NUMBER], ["1."]),
        # Letters after the digits are part of the number, like in C, e.g. for an enum member named 32BIT
        ("32BIT", [TokenType.NUMBER], ["32BIT"]),
        ("2LAYER", [TokenType.NUMBER], ["2LAYER"]),
        ("01BIT", [TokenType.NUMBER], ["01BIT"]),
        ("2É", [TokenType.NUMBER], ["2É"]),
        ("{", [TokenType.LBRACE], ["{"]),
        ("}", [TokenType.RBRACE], ["}"]),
        ("[", [TokenType.LBRACKET], ["["]),
        ("]", [TokenType.RBRACKET], ["]"]),
        ("(", [TokenType.LPAREN], ["("]),
        (")", [TokenType.RPAREN], [")"]),
        (";", [TokenType.SEMICOLON], [";"]),
        (",", [TokenType.COMMA], [","]),
        (":", [TokenType.COLON], [":"]),
        ("*", [TokenType.STAR], ["*"]),
        ("=", [TokenType.EQUALS], ["="]),
        ("+", [TokenType.PLUS], ["+"]),
        ("-", [TokenType.UNARY_MINUS], ["-"]),
        ("/", [TokenType.SLASH], ["/"]),
        ("%", [TokenType.PERCENT], ["%"]),
        ("&", [TokenType.AMPERSAND], ["&"]),
        ("|", [TokenType.PIPE], ["|"]),
        ("^", [TokenType.CARET], ["^"]),
        ("~", [TokenType.TILDE], ["~"]),
        ("<<", [TokenType.LSHIFT], ["<<"]),
        (">>", [TokenType.RSHIFT], [">>"]),
        ("a << b", [TokenType.IDENTIFIER, TokenType.LSHIFT, TokenType.IDENTIFIER], ["a", "<<", "b"]),
        ("x >> 2", [TokenType.IDENTIFIER, TokenType.RSHIFT, TokenType.NUMBER], ["x", ">>", "2"]),
        # Names with letters of any language, like in C
        ("café Ωmega_2", [TokenType.IDENTIFIER, TokenType.IDENTIFIER], ["café", "Ωmega_2"]),
        ("-1", [TokenType.UNARY_MINUS, TokenType.NUMBER], ["-", "1"]),
        (
            "(0) - 1",
            [TokenType.LPAREN, TokenType.NUMBER, TokenType.RPAREN, TokenType.MINUS, TokenType.NUMBER],
            ["(", "0", ")", "-", "1"],
        ),
        (
            "c[1] - 1",
            [
                TokenType.IDENTIFIER,
                TokenType.LBRACKET,
                TokenType.NUMBER,
                TokenType.RBRACKET,
                TokenType.MINUS,
                TokenType.NUMBER,
            ],
            ["c", "[", "1", "]", "-", "1"],
        ),
        ("1 - 1", [TokenType.NUMBER, TokenType.MINUS, TokenType.NUMBER], ["1", "-", "1"]),
        # Preprocessor directives
        ("#define FOO", [TokenType.PP_DEFINE, TokenType.IDENTIFIER], ["define", "FOO"]),
        ("#define FOO 42", [TokenType.PP_DEFINE, TokenType.IDENTIFIER, TokenType.STRING], ["define", "FOO", "42"]),
        (
            '#define FOO "hello"',
            [TokenType.PP_DEFINE, TokenType.IDENTIFIER, TokenType.STRING],
            ["define", "FOO", '"hello"'],
        ),
        (
            "#define FOO ADCRYPT\00",
            [TokenType.PP_DEFINE, TokenType.IDENTIFIER, TokenType.STRING],
            ["define", "FOO", "ADCRYPT\00"],
        ),
        ("#undef FOO", [TokenType.PP_UNDEF, TokenType.IDENTIFIER], ["undef", "FOO"]),
        ("#ifdef FOO", [TokenType.PP_IFDEF, TokenType.IDENTIFIER], ["ifdef", "FOO"]),
        ("#ifndef FOO", [TokenType.PP_IFNDEF, TokenType.IDENTIFIER], ["ifndef", "FOO"]),
        ("#else", [TokenType.PP_ELSE], ["else"]),
        ("#endif", [TokenType.PP_ENDIF], ["endif"]),
        ('#include "foo.h"', [TokenType.PP_INCLUDE, TokenType.STRING], ["include", "foo.h"]),
        ("#include <stdint.h>", [TokenType.PP_INCLUDE, TokenType.STRING], ["include", "<stdint.h>"]),
        ("#[]", [TokenType.PP_FLAGS], [""]),
        ("#[compiled=True]", [TokenType.PP_FLAGS], ["compiled=True"]),
        # Strings
        ('"hello world"', [TokenType.STRING], ['"hello world"']),
        ('"tab\tseparated"', [TokenType.STRING], ['"tab\tseparated"']),
        ('"quote: \'"', [TokenType.STRING], ['"quote: \'"']),
        ('"escaped \\"quote\\""', [TokenType.STRING], ['"escaped \\"quote\\""']),
        ('""', [TokenType.STRING], ['""']),
        # Character constants
        ("'A'", [TokenType.NUMBER], ["65"]),
        ("'\\n'", [TokenType.NUMBER], ["10"]),
        ("'\\''", [TokenType.NUMBER], ["39"]),
        ("'\\x41'", [TokenType.NUMBER], ["65"]),
        # Bytes
        ("b'abc'", [TokenType.BYTES], ["b'abc'"]),
        ('B"hello"', [TokenType.BYTES], ['b"hello"']),
        # Identifiers
        ("b_var", [TokenType.IDENTIFIER], ["b_var"]),
        ("hello", [TokenType.IDENTIFIER], ["hello"]),
        ("_my_var", [TokenType.IDENTIFIER], ["_my_var"]),
        ("UINT32", [TokenType.IDENTIFIER], ["UINT32"]),
        ("uint32_t", [TokenType.IDENTIFIER], ["uint32_t"]),
        # Combination
        (
            "uint32_t bit0:1;",
            [TokenType.IDENTIFIER, TokenType.IDENTIFIER, TokenType.COLON, TokenType.NUMBER, TokenType.SEMICOLON],
            ["uint32_t", "bit0", ":", "1", ";"],
        ),
        (
            "field[69]",
            [TokenType.IDENTIFIER, TokenType.LBRACKET, TokenType.NUMBER, TokenType.RBRACKET],
            ["field", "[", "69", "]"],
        ),
        (
            "A = 0, B = 1",
            [
                TokenType.IDENTIFIER,
                TokenType.EQUALS,
                TokenType.NUMBER,
                TokenType.COMMA,
                TokenType.IDENTIFIER,
                TokenType.EQUALS,
                TokenType.NUMBER,
            ],
            ["A", "=", "0", ",", "B", "=", "1"],
        ),
    ],
)
def test_token(src: str, types: list[TokenType], values: list[str]) -> None:
    """Test that various source strings produce the expected token types and values."""
    tokens = tokenize(src)
    assert len(tokens) == len(types) + 1  # +1 for the final EOF token
    assert tokens[-1].type == TokenType.EOF

    for token, type_, value in zip(tokens, types, values, strict=False):
        assert token.type == type_
        assert token.value == value


@pytest.mark.parametrize(
    ("src", "match"),
    [
        ("0b", "invalid binary literal"),
        ("0x", "invalid hexadecimal literal"),
        ("0888", "invalid octal literal"),
        ('"unterminated', "line 1: unterminated string literal"),
        ('"unterminated\n"', "line 1: unterminated string literal"),
        ("'unterminated", "line 1: unterminated string literal"),
        ("''", "line 1: invalid character constant ''"),
        ("'ab'", "line 1: invalid character constant 'ab'"),
        (r"'\x'", r"line 1: invalid character constant '\\x'"),
        ("#foobar", "unknown preprocessor directive"),
        ("#ifdef", "line 1: expected identifier after '#ifdef'"),
        ("#include", "unexpected end of input"),
        ("#include <missing_end", "unexpected end of input"),
        ('#include "missing_end\n#define A', "line 1: unterminated string literal"),
        ('#define A "x\ny"\n#define B 2\n', "line 1: unterminated string literal"),
        ('#define A "x\n#define B "y"\n', "line 1: unterminated string literal"),
        ('#define A "x', "line 1: unterminated string literal"),
        ("#define A 'x\n", "line 1: unterminated string literal"),
        ("#define A it's\n", "line 1: unterminated string literal"),
        ("/* unterminated", "line 1: unterminated comment"),
        ("struct a {\n    uint8 b; /* c\n};\n", "line 2: unterminated comment"),
        ("#define A 1 /* c\n#define B 2\n", "line 1: unterminated comment"),
        ("@", "unexpected character"),
        ("`", "unexpected character"),
        ("a€", "unexpected character '€'"),
        # Digits for str.isdigit(), but not for a number in C
        ("²", "unexpected character '²'"),
        ("٣", "unexpected character '٣'"),
    ],
)
def test_error(src: str, match: str) -> None:
    """Test that various invalid inputs raise a LexerError with the expected message."""
    with pytest.raises(LexerError, match=match):
        tokenize(src)


def test_error_context() -> None:
    """Test that a LexerError includes the surrounding lines as context."""
    src = "struct test {\n    uint32 a;\n    @invalid;\n    uint32 b;\n};"
    with pytest.raises(LexerError, match="line 3: unexpected character '@'") as exc_info:
        tokenize(src)

    assert str(exc_info.value) == textwrap.dedent(
        """\
        line 3: unexpected character '@'
          1: struct test {
          2:     uint32 a;
          3:     @invalid;
        """.rstrip()
    )


def test_error_context_form_feed() -> None:
    """Test that the context of an error shows the correct line after a form feed, which doesn't end a line."""
    with pytest.raises(LexerError) as exc_info:
        tokenize("uint8 a;\f\r\n@")

    assert str(exc_info.value) == "line 2: unexpected character '@'\n  1: uint8 a;\f\n  2: @"


def test_line_and_column_tracking() -> None:
    """Test that the lexer correctly tracks line and column numbers."""
    src = "a\n  b\nc"
    tokens = tokenize(src)
    assert tokens[0].type == TokenType.IDENTIFIER
    assert tokens[0].value == "a"
    assert tokens[0].line == 1
    assert tokens[0].column == 1

    assert tokens[1].type == TokenType.IDENTIFIER
    assert tokens[1].value == "b"
    assert tokens[1].line == 2
    assert tokens[1].column == 3

    assert tokens[2].type == TokenType.IDENTIFIER
    assert tokens[2].value == "c"
    assert tokens[2].line == 3
    assert tokens[2].column == 1
