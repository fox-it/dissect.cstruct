from __future__ import annotations

import argparse
import ast
import importlib
import importlib.util
import logging
import re
import textwrap
from collections import Counter
from keyword import iskeyword
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unicodedata import is_normalized

import dissect.cstruct
from dissect.cstruct import types
from dissect.cstruct.cstruct import _RESERVED_NAMES, cstruct

if TYPE_CHECKING:
    from collections.abc import Iterable
    from types import ModuleType

log = logging.getLogger(__name__)

# E.g. #define A 0x41, to write the number in the stub like the definition does
_RE_HEX_DEFINE = re.compile(r"#[ \t]*define[ \t]+(\w+)[ \t]+(0[xX][0-9a-fA-F]+)")

# A field also accepts values of the Python type that its type is based on, e.g. 1 for a uint8 field
_VALUE_TYPES = {
    int: "__builtin__.int",
    float: "__builtin__.float",
    bytes: "__builtin__.bytes",
    str: "__builtin__.str",
    list: "__builtin__.list[__typing__.Any]",
}


def _element_type(type_: type[types.BaseType]) -> type[types.BaseType]:
    """Return the type that a pointer or array type ends in, e.g. uint8 for uint8*[2]."""
    while issubclass(type_, (types.Pointer, types.BaseArray)):
        type_ = type_.__type__
    return type_


def _is_inlined(type_: type[types.BaseType]) -> bool:
    """Return whether only the fields of a structure use the type, e.g. ``struct { ... } x``, so no name declares it."""
    return (
        issubclass(type_, types.Structure)
        and type_.__name__ not in type_.__cs__.types
        # E.g. typedef struct { ... } foo[2];
        and all(_element_type(other) is not type_ for other in type_.__cs__.types.values())
    )


def _ignore_override(base: type[types.BaseType], name: str) -> str:
    """Return a comment that silences type checkers for a name that hides one of the base, e.g. a field named write."""
    # Without an error code, because mypy and ty only accept their own codes
    # dir() of an enum leaves out name and value, and type.__dir__() doesn't
    return "  # type: ignore" if name in type.__dir__(base) else ""


def _base_name(type_: type[types.BaseType]) -> str:
    """Return the name of the closest base class that ``dissect.cstruct`` exports, which the stub refers to.

    E.g. BaseType for a custom type, or Structure for a declarative structure, of which the base class is Struct.
    """
    return next(base.__name__ for base in type_.__mro__[1:] if getattr(dissect.cstruct, base.__name__, None) is base)


def _is_valid_name(name: str) -> bool:
    """Return whether Python can declare the name, e.g. ``type`` can be declared, but ``None`` and ``class`` can't."""
    # Python normalizes names in code
    return name.isidentifier() and is_normalized("NFKC", name) and not iskeyword(name) and name != "__debug__"


def _is_valid_cstruct_name(name: str) -> bool:
    """Return whether the name can be an attribute of a cstruct instance, e.g. ``load`` is always the method."""
    return _is_valid_name(name) and name not in _RESERVED_NAMES


def _type_typehint(type_: Any, cls_names: dict[cstruct, str]) -> str | None:
    """Return the type hint of a type that the stub declares, e.g. ``_c_structure.Test``, or None for anything else."""
    if (
        isinstance(type_, types.MetaType)
        and type_.__cs__ in cls_names
        and _element_type(type_).__name__ in type_.__cs__.types
    ):
        return generate_typehint(type_, prefix=f"{cls_names[type_.__cs__]}.", module_prefix="__cs__.")
    return None


def _value_typehint(value: Any, cls_names: dict[cstruct, str]) -> str:
    """Return the type hint of a value, e.g. ``dict[int, str]`` for ``{1: "a"}``."""

    def union(values: Iterable[Any]) -> str:
        # Sorted, because the order of a set differs between runs
        return " | ".join(sorted({_value_typehint(value, cls_names) for value in values})) or "__typing__.Any"

    type_ = type(value)
    if value is None:
        return "None"
    if type_ is bool:
        return "__builtin__.bool"
    if type_ is tuple:
        return f"__builtin__.tuple[{', '.join(_value_typehint(item, cls_names) for item in value) or '()'}]"
    if type_ in (list, set, frozenset):
        return f"__builtin__.{type_.__name__}[{union(value)}]"
    if type_ is dict:
        return f"__builtin__.dict[{union(value)}, {union(value.values())}]"
    if type_hint := _type_typehint(value, cls_names):
        return f"__builtin__.type[{type_hint}]"
    if type_hint := _type_typehint(type_, cls_names):
        return type_hint

    for base, type_hint in _VALUE_TYPES.items():
        if isinstance(value, base):
            return type_hint
    raise TypeError(f"Unknown type: {type_}")


def _definitions(source: str) -> dict[str, tuple[ast.AST, bool]]:
    """Return the names that a module defines, without the names that it imports.

    Each name has the node that defines it, and whether the module has a blank line before it.
    """
    result = {}
    lines = source.split("\n")
    end = 0

    for statement in ast.parse(source).body:
        spaced = any(not line.strip() for line in lines[end : statement.lineno - 1])
        end = statement.end_lineno

        nodes = [statement]
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                result.setdefault(node.name, (node, spaced))
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                result.setdefault(node.id, (node, spaced))
                # E.g. no blank line between a and b for a, b = 1, 2
                spaced = False
            # The variables of a comprehension aren't names of the module
            elif not isinstance(node, ast.comprehension):
                nodes.extend(ast.iter_child_nodes(node))

    return result


def _constants(source: str) -> dict[str, str]:
    """Return the constant numbers, strings and bytes of a module as in the source, e.g. ``0x41`` for ``A = 0x41``."""
    result = {}
    tree = ast.parse(source)
    # A name that is assigned more than once isn't a constant, e.g. a counter that a function changes
    counts = Counter(
        node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    )

    for statement in tree.body:
        if not isinstance(statement, ast.Assign) or not isinstance(value := statement.value, ast.Constant):
            continue

        # A value on more than one line is a definition, or needs parentheses
        if type(value.value) in (int, float, str, bytes) and value.lineno == value.end_lineno:
            for target in statement.targets:
                if isinstance(target, ast.Name) and counts[target.id] == 1:
                    result[target.id] = ast.get_source_segment(source, value)

    return result


def load_module(path: Path, base: Path) -> ModuleType | None:
    try:
        relative_path = path.relative_to(base)
        module_tuple = (*relative_path.parent.parts, relative_path.stem)
        spec = importlib.util.spec_from_file_location(".".join(module_tuple), path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception as e:
        log.warning("Unable to import %s", path)
        log.debug("Error while trying to import module %s", path, exc_info=e)
        return None

    return module


def generate_file_stub(path: Path, base: Path) -> str:
    tmp_module = load_module(path, base)
    if tmp_module is None or not hasattr(tmp_module, "cstruct"):
        return ""

    source = importlib.util.decode_source(path.read_bytes())
    definitions = _definitions(source)
    constants = _constants(source)
    hex_defines = {(name, int(value, 16)): value for name, value in _RE_HEX_DEFINE.findall(source)}
    # The class that declares the types of a cstruct instance, e.g. _c_structure for c_structure
    cls_names = {}
    used_names = set(definitions)
    for name in definitions:
        obj = getattr(tmp_module, name, None)
        if isinstance(obj, cstruct) and obj not in cls_names:
            cls_name = f"_{name}"
            # The module can also define _c_structure, so prefix until there's no longer a clash
            while cls_name in used_names:
                cls_name = f"_{cls_name}"
            used_names.add(cls_name)
            cls_names[obj] = cls_name

    if not cls_names:
        return ""

    header = [
        "# Generated by cstruct-stubgen",
        # Ruff replaces long strings, bytes and numbers with ..., so their type is lost
        # RUF100 is for a stub without such a value, where Ruff removes the comment
        "# ruff: noqa: PYI053, PYI054, RUF100",
        # Pyright sees the name __builtins__ as Any
        "import builtins as __builtin__",
        "import typing as __typing__",
        "",
        "import dissect.cstruct as __cs__",
        "",
    ]
    body = []
    # Keep the blank lines between the names of the module
    add_blank = False
    declared = set()

    for name, (node, spaced) in definitions.items():
        add_blank |= spaced

        # E.g. after del name
        if not hasattr(tmp_module, name):
            continue

        obj = getattr(tmp_module, name)
        if isinstance(obj, cstruct):
            cls_name = cls_names[obj]
            stub = f"{name}: __typing__.TypeAlias = {cls_name}"
            # Not for a second name of the same instance, e.g. c_structure = c_structure_le
            if obj not in declared:
                declared.add(obj)
                cstruct_stub = generate_cstruct_stub(obj, "__cs__.", cls_name, hex_defines).rstrip("\n")
                comment = (
                    f"# Technically `{name}` is an instance of `{cls_name}`, but then we can't use it in type hints"
                )
                stub = f"{cstruct_stub}\n\n{comment}\n{stub}"
                add_blank = True
        elif type_hint := _type_typehint(obj, cls_names):
            # E.g. Test = c_structure.Test
            stub = f"{name}: __typing__.TypeAlias = {type_hint}"
            # A declarative structure can have methods
            if isinstance(node, ast.ClassDef) and any(
                isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) for item in node.body
            ):
                log.warning("Skipping the methods of %s in %s, they have to be added to the stub manually", name, path)
        elif name in constants:
            stub = f"{name}: __typing__.Final = {constants[name]}"
        elif obj is None:
            # E.g. a cache that is set later, or an optional module that isn't installed
            stub = f"{name}: __typing__.Any | None"
        elif isinstance(node, ast.Name):
            try:
                type_hint = _value_typehint(obj, cls_names)
            except TypeError as e:
                log.warning("Unable to determine the type of %s in %s, using Any", name, path)
                log.debug("", exc_info=e)
                type_hint = "__typing__.Any"
            stub = f"{name}: {type_hint}"
        else:
            log.warning("Skipping %s in %s, functions and classes have to be added to the stub manually", name, path)
            continue

        if add_blank and body:
            body.append("")
        body.append(stub)
        add_blank = False

    return "\n".join([*header, *body, ""])


def generate_cstruct_stub(
    cs: cstruct,
    module_prefix: str = "",
    cls_name: str = "cstruct",
    hex_defines: dict[tuple[str, Any], str] | None = None,
) -> str:
    empty_cs = cstruct()

    cs_prefix = f"{cls_name}."
    header = [f"class {cls_name}({module_prefix}cstruct):"]
    body = []
    indent = " " * 4

    # Constants first
    for name, value in cs.consts.items():
        if name in empty_cs.consts:
            continue

        is_final = value is None or type(value) in (bool, int, float, str, bytes)
        value_repr = (hex_defines or {}).get((name, value), repr(value)) if is_final else "..."

        # Mypy doesn't accept larger integers in Literal
        is_literal_int = type(value) is int and abs(value) < 2**63
        if value is None or type(value) in (bool, str, bytes) or is_literal_int:
            type_hint = f"__typing__.Literal[{value_repr}]"
        else:
            # Literal can't hold other values, e.g. 2.0 or a member of an anonymous enum, so use their type
            type_hint = next((hint for base, hint in _VALUE_TYPES.items() if isinstance(value, base)), "__typing__.Any")

        comment = ""
        if name in empty_cs.types:
            # E.g. #define INT 1 hides the type INT, which type checkers see as an incompatible override
            # Pyright uses the type INT for a Final without a type
            type_hint = f"__typing__.Final[{type_hint}]"
            comment = "  # type: ignore"
        elif is_final:
            type_hint = "__typing__.Final"

        body.append((name, f"{name}: {type_hint} = {value_repr}{comment}"))

    defined_names = set()

    # Then types
    for name, type_ in cs.types.items():
        if name in empty_cs.types:
            continue

        if type_.__name__ in empty_cs.types:
            stub = f"{name}: __typing__.TypeAlias = {cs_prefix}{type_.__name__}"
        elif issubclass(type_, (types.Pointer, types.BaseArray)):
            # E.g. foo: TypeAlias = CharArray for typedef char foo[4]
            # Its type name, e.g. char[4], isn't declared, so a second typedef of it can't refer to that name
            typehint = generate_typehint(type_, prefix=cs_prefix, module_prefix=module_prefix)
            stub = f"{name}: __typing__.TypeAlias = {typehint}"

            # The structure of e.g. typedef struct { ... } foo[2]; has no name in the types, so declare it here
            element = _element_type(type_)
            is_named = element.__name__ in cs.types or element.__name__ in defined_names
            if issubclass(element, types.Structure) and not is_named:
                defined_names.add(element.__name__)
                element_stub = generate_structure_stub(element, cs_prefix=cs_prefix, module_prefix=module_prefix)
                stub = f"{element_stub}\n{stub}"
        elif type_.__name__ in defined_names:
            # Create an alias to the type if we have already seen it before.
            stub = f"{name}: __typing__.TypeAlias = {generate_typehint(type_, module_prefix=module_prefix)}"
        elif issubclass(type_, (types.Enum, types.Flag)):
            stub = generate_enum_stub(type_, cs_prefix=cs_prefix, module_prefix=module_prefix)
        elif issubclass(type_, types.Structure):
            stub = generate_structure_stub(type_, cs_prefix=cs_prefix, module_prefix=module_prefix)
        elif issubclass(type_, types.BaseType):
            stub = generate_generic_stub(type_, cs_prefix=cs_prefix, module_prefix=module_prefix)
        else:
            raise TypeError(f"Unknown type: {type_}")

        defined_names.add(type_.__name__)

        body.append((name, stub))

    # Python can't declare a name such as None, and load stays the method, so they're commented out
    lines = [textwrap.indent(stub, indent if _is_valid_cstruct_name(name) else f"{indent}# ") for name, stub in body]
    # A class needs a statement, also if all names are commented out
    if not any(_is_valid_cstruct_name(name) for name, _ in body):
        lines.append(textwrap.indent("...", prefix=indent))

    return "\n".join(header + lines)


def generate_typehint(
    type_: type[types.BaseType],
    prefix: str = "",
    module_prefix: str = "",
) -> str:
    if issubclass(type_, types.CharArray):
        return f"{module_prefix}CharArray"
    if issubclass(type_, types.WcharArray):
        return f"{module_prefix}WcharArray"
    if issubclass(type_, types.VoidArray):
        return f"{module_prefix}VoidArray"
    if issubclass(type_, types.Pointer):
        return f"{module_prefix}Pointer[{generate_typehint(type_.__type__, prefix, module_prefix)}]"
    if issubclass(type_, types.Array):
        return f"{module_prefix}Array[{generate_typehint(type_.__type__, prefix, module_prefix)}]"
    if not _is_valid_cstruct_name(type_.__name__):
        # The stub of a type named e.g. None or load is commented out, so refer to its base type, e.g. Structure
        return f"{module_prefix}{_base_name(type_)}"
    return f"{prefix}{type_.__name__}"


def generate_generic_stub(
    type_: type[types.BaseType],
    name_prefix: str = "",
    cs_prefix: str = "",
    module_prefix: str = "",
) -> str:
    return f"class {name_prefix}{type_.__name__}({module_prefix}{_base_name(type_)}): ...\n"


def generate_enum_stub(
    enum: type[types.Enum | types.Flag],
    name_prefix: str = "",
    cs_prefix: str = "",
    module_prefix: str = "",
) -> str:
    result = [f"class {name_prefix}{enum.__name__}({module_prefix}{_base_name(enum)}):"]
    # Python can't declare a member such as None, so it's commented out
    result.extend(
        f"    {key} = ...{_ignore_override(enum.__base__, key)}" if _is_valid_name(key) else f"    # {key} = ..."
        for key in enum.__members__
    )
    # A class needs a statement, e.g. for enum A { None = 0 }
    if not any(_is_valid_name(key) for key in enum.__members__):
        result.append("    ...")
    result.append("")

    return "\n".join(result)


def generate_structure_stub(
    structure: type[types.Structure],
    name_prefix: str = "",
    cs_prefix: str = "",
    module_prefix: str = "",
) -> str:
    result = [f"class {name_prefix}{structure.__name__}({module_prefix}{_base_name(structure)}):"]
    indent = " " * 4

    # Fields can be named self, so prefix until there's no longer a clash
    instance = "self"
    while instance in structure.__members__:
        instance = f"_{instance}"

    arg_hints = {}
    # A structure that isn't declared under its own name is declared in this class, once, e.g. for struct { ... } x, y;
    inlined_types = set()
    for field_name, field in structure.__members__.items():
        nested_type = _element_type(field.type)
        inlined = _is_inlined(nested_type)
        if inlined and nested_type not in inlined_types:
            inlined_types.add(nested_type)
            inline_stub = generate_structure_stub(nested_type, cs_prefix=cs_prefix, module_prefix=module_prefix)
            result.append(textwrap.indent(inline_stub, prefix=indent))

        # Character bit fields are integers, e.g. uint8 for char c : 4
        type_ = field.bits_type if field.bits and issubclass(field.type, (types.Char, types.Wchar)) else field.type
        type_hint = generate_typehint(type_, "" if inlined else f"{cs_prefix}", module_prefix)
        # E.g. uint8 | __builtin__.int
        value_types = (hint for base, hint in _VALUE_TYPES.items() if issubclass(type_, base))
        arg_hints[field_name] = " | ".join([type_hint, *value_types])

        # Python can't declare a field such as None, so it's commented out
        prefix = indent if _is_valid_name(field_name) else f"{indent}# "
        result.append(f"{prefix}{field_name}: {type_hint}{_ignore_override(structure.__base__, field_name)}")

    # __init__ takes an anonymous structure or union as one argument instead of its fields
    args = [instance, "/"]
    for field_name, field in structure.__lookup__.items():
        if field.name is None and issubclass(field.type, types.Structure):
            if field.type.__name__ in structure.__cs__.types:
                # E.g. A for struct A;
                arg_hint = generate_typehint(field.type, cs_prefix, module_prefix)
            else:
                # E.g. __anonymous_0__ for union { uint8 a; uint8 b; }
                inline_stub = generate_structure_stub(field.type, cs_prefix=cs_prefix, module_prefix=module_prefix)
                result.append(textwrap.indent(inline_stub, prefix=indent))
                arg_hint = field.type.__name__
        else:
            arg_hint = arg_hints[field_name]

        if _is_valid_name(field_name):
            args.append(f"{field_name}: {arg_hint} | None = ...")
        elif "*" not in args:
            # The next fields would get the position of this one, so they can only be passed by keyword
            args.append("*")

    # A bare * needs a keyword-only parameter after it
    if args[-1] == "*":
        args.pop()

    result.append(textwrap.indent("@__typing__.overload", prefix=indent))
    result.append(textwrap.indent(f"def __init__({', '.join(args)}): ...", prefix=indent))
    result.append(textwrap.indent("@__typing__.overload", prefix=indent))
    fh_hint = "__builtin__.bytes | __builtin__.memoryview | __builtin__.bytearray | __typing__.BinaryIO"
    result.append(textwrap.indent(f"def __init__({instance}, fh: {fh_hint}, /): ...", prefix=indent))
    result.append("")
    return "\n".join(result)


def setup_logger(verbosity: int) -> None:
    level = logging.INFO
    if verbosity >= 1:
        level = logging.DEBUG

    logging.basicConfig(level=level)


def main() -> None:
    parser = argparse.ArgumentParser(
        "cstruct-stubify",
        description="Create .pyi stub files for cstruct definitions",
        epilog="NOTE: This tool will only generate stubs for the cstruct definitions and variables in a file, not functions and classes. Manual fixups may be required.",  # noqa: E501
    )
    parser.add_argument("path", type=Path, help="path to the file or directory to create stubs for")
    parser.add_argument("-v", "--verbose", action="count", default=0)
    args = parser.parse_args()

    setup_logger(args.verbose)

    path: Path = args.path
    for file in path.rglob("*.py") if path.is_dir() else [path]:
        if file.is_file() and file.suffix == ".py":
            stub = generate_file_stub(file, path)
            if not stub:
                continue

            stub_file = file.with_suffix(".pyi")
            log.info("Writing stub of file %s to %s", file, stub_file.name)
            stub_file.write_text(stub)


if __name__ == "__main__":
    main()
