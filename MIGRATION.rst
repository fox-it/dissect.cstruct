Migrating from dissect.cstruct v4 to v5
=======================================

This guide lists what you need to change when you upgrade code that uses dissect.cstruct v4 to v5.
It's written for v4.7, the latest v4 release. If you use an older v4 release, also check the ``CHANGELOG.md``.

Most v4 code keeps working. In short:

- Some definitions that loaded in v4 now raise an error during ``load``, see `Definitions`_.
- Bit fields are laid out like MSVC does, and signed bit fields are signed, see `Bit fields`_.
- Values aren't converted when they're written, and ``char`` doesn't accept a ``str`` anymore, see
  `Creating and writing values`_.
- Custom types need an ``endian`` argument in their ``_read`` and ``_write`` methods, see `Custom types`_.
- A few modules, functions and attributes are renamed or removed, see `Removed and renamed`_.
- Most type attributes are now dunder names. The old names still work, but give a ``DeprecationWarning``,
  see `Deprecated attributes`_.
- Errors are raised for invalid definitions and values that v4 accepted, and the exceptions have a new hierarchy,
  see `Errors`_.

v5 also fixes many bugs and cases of undefined behaviour, so it does what you'd expect where v4 silently gave wrong
results. Code that relied on such behaviour, often without noticing, needs to change. The v4 behaviour that was a bug
is marked with |bug| in this guide.

.. |bug| replace:: :sup:`bug`

.. TODO: Link the v5 release notes here once v5 is released.


Supporting both versions
------------------------

If your project has to work with both v4 and v5 for a while, prefer the names that exist in both:

.. list-table::
   :header-rows: 1

   * - Instead of
     - Use (works in v4 and v5)
   * - ``from dissect.cstruct.utils import dumpstruct, hexdump``
     - ``from dissect.cstruct import dumpstruct, hexdump``
   * - ``from dissect.cstruct.exceptions import ParserError``
     - ``from dissect.cstruct import ParserError``
       (also ``Error``, ``ResolveError`` and ``NullPointerDereference``)
   * - ``cls.size``
     - ``len(cls)``
   * - ``cls.fields``
     - ``cls.__fields__`` (a list of fields in both versions)
   * - ``obj.dumps()``, ``obj.write(fh)``
     - ``cls.dumps(obj)``, ``cls.write(fh, obj)``
   * - ``cs.char(0x41)`` |bug|
     - ``b"A"``
   * - A ``str`` for a ``char`` field, e.g. ``name="abcd"`` |bug|
     - ``name=b"abcd"``
   * - Bytes as the value of a ``uint8`` array, e.g. ``obj.values = b"\x01\x02"`` for ``uint8 values[2];`` |bug|
     - A list, e.g. ``obj.values = [1, 2]`` or ``list(b"\x01\x02")``, see `Writing doesn't convert values`_
   * - ``hexdump(data, None, 0, "", "string")``
     - ``hexdump(data, output="string")`` (keyword arguments)

To find the remaining deprecated names, run your tests with deprecation warnings turned into errors:

.. code-block:: console

    $ python -W error::DeprecationWarning -m pytest


Definitions
-----------

The lexer and parser are rewritten and check definitions more strictly. Some definitions that loaded in v4 now
raise an error during ``load``. The error includes the line of the definition.

Declarator names after a structure no longer define a type
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

In v4, the name after the closing brace of a structure defined a type, as if it were a ``typedef``.
In C, and in v5, it declares a variable, so the name is not a type. Using it as a type raises a ``ResolveError``:

.. code-block:: c

    struct {
        uint32 tv_sec;
    } time_t;

    struct entry {
        struct time_t ll_time;   // v5: ResolveError: Unknown type time_t
    };

Add ``typedef``, or give the structure the name. Both work in v4 and v5:

.. code-block:: c

    typedef struct {
        uint32 tv_sec;
    } time_t;

    // or

    struct time_t {
        uint32 tv_sec;
    };

This also applies to more than one name, e.g. ``struct a { ... } b, c;`` defined ``a``, ``b`` and ``c`` in v4,
and only ``a`` in v5.

Lookups (``$name = {...}``) are removed
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

v4 supported lookup tables in definitions, available as ``cs.lookups``:

.. code-block:: c

    #define TYPE_FILE 1
    $type_names = {'TYPE_FILE': 'file'}

v5 raises a ``LexerError`` for the ``$``, and ``cs.lookups`` no longer exists. Use an ``enum`` instead, or build the
dict in Python:

.. code-block:: python

    cs = cstruct(cdef)
    type_names = {cs.TYPE_FILE: "file"}

Errors that v4 raised later, or not at all
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. list-table::
   :header-rows: 1

   * - Definition
     - v4
     - v5
   * - An invalid expression, e.g. ``char a[n +];``
     - loads, raises ``ExpressionParserError`` on every read
     - ``ParserError`` during ``load``
   * - A constant that can't be calculated, e.g. ``#define X (1/0)``
     - ``ZeroDivisionError``
     - ``ParserError``
   * - A bit field of a type that isn't an integer, ``char``, ``wchar``, enum or flag, e.g. ``float a:4;``
     - loads, gives wrong values when read or written
     - ``DefinitionError``
   * - A syntax error, e.g. a missing ``;``
     - often a confusing ``ResolveError``
     - ``ParserError`` with the line
   * - A missing comma between enum or flag members, e.g. ``ABS = 0xfff1`` and ``COMMON = 0xfff2`` on two lines
     - loads
     - ``ParserError: Unmatched token: '='``

Escape sequences in a definition in Python code
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

In a normal Python string, ``\n`` is already a newline, so the definition gets a real line break between the quotes
of a character constant. v4 silently loaded such a constant as ``'``, v5 raises a ``LexerError``:

.. code-block:: python

    cdef = """
    #define LINE_END    '\n'    // v5: LexerError: unterminated string literal
    """

Escape the backslash, or make the definition a raw string. Both work in v4 and v5, and give a newline:

.. code-block:: python

    cdef = """
    #define LINE_END    '\\n'
    """

    cdef = r"""
    #define LINE_END    '\n'
    """

Bit fields
^^^^^^^^^^

Bit fields are laid out like MSVC does: bit fields of types with the same size share a storage unit, and a bit field
that doesn't fit in the rest of its storage unit starts a new one. Some structures with bit fields therefore have a
different size than in v4, so check ``len()`` of your structures after upgrading.

.. list-table::
   :header-rows: 1

   * - Definition or value
     - v4
     - v5
   * - Types with the same size but a different sign, e.g. ``uint32 a:4; int32 b:4;``
     - a storage unit for each type, 8 bytes
     - one storage unit, 4 bytes
   * - A bit field that doesn't fit in the rest of its storage unit, e.g. ``uint8 a:4; uint8 b:6;``
     - ``ValueError: Straddled bit fields are unsupported``
     - a new storage unit for ``b``, 2 bytes
   * - A signed bit field, e.g. ``int8 a:4`` with the bits ``1111``
     - reads ``15``, and writing ``-1`` also sets the bits of the fields next to it |bug|
     - reads ``-1``, and writes ``-1`` as ``1111``
   * - A value that doesn't fit, e.g. ``0x1f`` for ``uint8 a:4``
     - also sets the bits of the fields next to it |bug|
     - ``WriteError``
   * - A bit field in a union, e.g. ``union { int8 a:4; uint8 b; }`` with the byte ``0x9e``
     - ``a`` is ``-98``, the whole byte |bug|
     - ``a`` is ``-2``, the first 4 bits
   * - Native endianness (``@`` or ``=``) on a little-endian system
     - read and written differently than with ``<`` |bug|
     - the byte order of the system, like integers

A bit field of a type that isn't an integer, ``char``, ``wchar``, enum or flag raises a ``DefinitionError``, see
above. ``BitBuffer`` is no longer used, see `Deprecated attributes`_.


Custom types
------------

The internal ``_read`` and ``_write`` methods of types now receive the endianness as a keyword-only ``endian``
argument, and ``context`` is passed as a keyword. This is what lets a single call override the endianness, see
`New in v5`_. A custom type with the v4 signatures raises a ``TypeError`` on every read and write in v5:

.. code-block:: python

    class Varint(int, BaseType):
        @classmethod
        def _read(cls, stream, context=None):  # v5: TypeError: got an unexpected keyword argument 'endian'
            ...

        @classmethod
        def _write(cls, stream, data):
            ...

``add_custom_type()`` checks this and raises a ``DefinitionError``, e.g. "Custom type Varint is missing the 'endian'
keyword-only parameter in its _read method". Add the ``endian`` argument, with a default so v4 can still call the
methods:

.. code-block:: python

    class Varint(int, BaseType):
        @classmethod
        def _read(cls, stream, context=None, *, endian="<"):
            ...

        @classmethod
        def _write(cls, stream, data, *, endian="<"):
            ...

This works in v4 and v5. Two more things to check:

- Keep the name ``context`` for the second parameter. v4 passed it by position, but v5 passes it as a keyword.
- The same applies to ``_read_array``, ``_read_0``, ``_write_array`` and ``_write_0`` if your type overrides them.

If the type itself depends on the byte order, use ``endian`` instead of a fixed one. It's always one of the
``struct`` format characters ``<``, ``>``, ``!``, ``@`` or ``=``, also when the user passed ``"little"`` or
``"big"``, so it can be used directly:

.. code-block:: python

    @classmethod
    def _read(cls, stream, context=None, *, endian="<"):
        return cls(struct.unpack(f"{endian}H", stream.read(2))[0])


Removed and renamed
-------------------

Modules
^^^^^^^

.. list-table::
   :header-rows: 1

   * - v4
     - v5
   * - ``dissect.cstruct.utils``
     - ``dissect.cstruct.util`` (``pack``, ``unpack``, ``p8``, ``u32``, ``swap`` and so on)
   * - ``dissect.cstruct.utils.dumpstruct``, ``dissect.cstruct.utils.hexdump``
     - ``dissect.cstruct.dump.dumpstruct``, ``dissect.cstruct.dump.hexdump``
   * - ``dissect.cstruct.exceptions``
     - ``dissect.cstruct.exception``

Everything that ``dissect.cstruct`` itself exports in v4 is still exported in v5, so
``from dissect.cstruct import ...`` doesn't need to change.

Functions and attributes
^^^^^^^^^^^^^^^^^^^^^^^^

.. list-table::
   :header-rows: 1

   * - v4
     - v5
   * - ``compiler.compile(cls)``, ``compiler.Compiler().compile(cls)``
     - ``compiler.compile_structure(cls)``
   * - ``cs.lookups``
     - removed, see `Lookups ($name = {...}) are removed`_
   * - ``union._buf``, ``union._endian`` (internal attributes of a union instance)
     - ``union.__buf__``, ``union.__endian__``
   * - ``hexdump()`` accepted positional arguments after ``data``, e.g. ``hexdump(data, None, 0x10)``
     - keyword arguments only, e.g. ``hexdump(data, offset=0x10)``. Positional arguments raise a ``TypeError``.
   * - ``dumpstruct(obj, data, offset, color, output)``
     - ``dumpstruct(obj, data, offset, color, autoskip, output)``, so pass ``output`` as a keyword, e.g.
       ``dumpstruct(obj, color=False, output="string")``. A positional ``output`` such as
       ``dumpstruct(obj, None, 0, False, "string")`` is taken as ``autoskip`` without an error, and the result is
       printed instead of returned.

Exceptions
^^^^^^^^^^

- ``ArraySizeError`` is removed. A value that is longer than its static array raises a ``WriteError``.
- ``ExpressionTokenizerError`` is removed. An invalid expression raises an ``ExpressionParserError``,
  or a ``LexerError`` while loading a definition.

See `Errors`_ for the new hierarchy.


Deprecated attributes
---------------------

Most attributes of types are renamed to dunder names, so they can't clash with the names of fields.
The old names still work in v5, but give a ``DeprecationWarning``. They will be removed in v5.2.

.. list-table::
   :header-rows: 1

   * - v4
     - v5
     - Works in v4 and v5
   * - ``cls.cs``
     - ``cls.__cs__``
     -
   * - ``cls.size``
     - ``cls.__size__``, ``len(cls)``, ``sizeof(cls)``
     - ``len(cls)``
   * - ``cls.dynamic``
     - ``cls.__dynamic__``
     -
   * - ``cls.alignment``
     - ``cls.__alignment__``
     -
   * - ``cls.ArrayType``
     - ``cls.__ArrayType__``
     -
   * - ``cls.signed`` (integer and LEB128 types)
     - ``cls.__signed__``
     -
   * - ``cls.packchar`` (packed types such as ``uint8`` and ``float``)
     - ``cls.__fmt__``
     -
   * - ``array.type``
     - ``array.__type__``
     -
   * - ``array.num_entries``
     - ``array.__num_entries__``
     -
   * - ``array.null_terminated``
     - ``array.__null_terminated__``
     -
   * - ``struct.fields``
     - ``struct.__members__``
     - ``struct.__fields__`` (a list instead of a dict)
   * - ``struct.lookup``
     - ``struct.__lookup__``
     -
   * - ``cs.typedefs``
     - ``cs.types``
     -

``cls`` is any type, ``array`` an array type such as ``cs.uint8[4]`` and ``struct`` a structure or union type.

To look up a type by name, use ``cs.resolve(name)`` instead of ``cs.typedefs`` or ``cs.types``. It works in v4 and v5,
and raises a ``ResolveError`` for an unknown name.

These methods and classes are deprecated too:

.. list-table::
   :header-rows: 1

   * - v4
     - v5
     - Works in v4 and v5
   * - ``obj.dumps()``
     - ``dumps(obj)`` or ``cls.dumps(obj)``
     - ``cls.dumps(obj)``
   * - ``obj.write(fh)``
     - ``cls.write(fh, obj)``
     - ``cls.write(fh, obj)``
   * - ``BitBuffer``
     - none, structures and unions read and write their bit fields themselves
     -

``dumps`` can be imported from ``dissect.cstruct``.


Errors
------

All errors are subclasses of ``dissect.cstruct.Error``:

.. code-block:: text

    Error
    ├── DefinitionError (also a ValueError)    invalid definitions, raised by load()
    │   ├── LexerError
    │   ├── ParserError
    │   ├── ResolveError
    │   └── ExpressionParserError
    │       └── UnknownIdentifierError
    ├── ReadError (also a ValueError)          data that can't be parsed
    │   └── NullPointerDereference
    ├── WriteError (also a ValueError)         values that can't be written
    └── EOFError (also the built-in EOFError)  not enough data

``ParserError``, ``ResolveError`` and ``NullPointerDereference`` still exist, so ``except`` clauses for them keep
working. ``except EOFError`` also keeps working, because the new ``EOFError`` is a subclass of the built-in one.

Errors that changed
^^^^^^^^^^^^^^^^^^^

v5 raises its own errors for the problems that normal use of dissect.cstruct can run into, instead of errors such as
``struct.error`` that only show how it's implemented. Some of these changes also fix bugs, where v4 silently wrote
wrong data:

.. list-table::
   :header-rows: 1

   * - Situation
     - v4
     - v5
   * - A value that doesn't fit its type, e.g. ``70000`` for a ``uint16``
     - ``struct.error``
     - ``WriteError``, with the ``struct.error`` as its cause
   * - A value that is longer than its static array, e.g. ``"a😀"`` for ``wchar s[2]``, because a surrogate pair
       such as an emoji takes two entries
     - written as is, moving the fields after it |bug|
     - ``WriteError``
   * - More than one character for a ``char`` or ``wchar``
     - written as is, moving the fields after it |bug|
     - ``WriteError``
   * - Writing an object that misses a field
     - writes the default value |bug|
     - ``WriteError``
   * - ``write()`` to an object that isn't a stream
     - ``AttributeError`` |bug|
     - ``TypeError``
   * - Arithmetic errors in expressions while reading, e.g. a division by zero
     - ``ZeroDivisionError``
     - ``ReadError``
   * - Not enough data for a ``wchar`` array
     - built-in ``EOFError`` without a message
     - ``dissect.cstruct.EOFError``, e.g. ``Read 3 bytes, but expected 4``

If your code catches ``struct.error`` when writing, catch ``WriteError`` instead. To catch both in a project that
supports both versions, use ``except (struct.error, ValueError)``.

The message of a ``WriteError`` names the field with the invalid value, including the index in an array, e.g.
``Cannot write outer.arr[1].y: 'B' format requires 0 <= number <= 255``.


Creating and writing values
---------------------------

``char`` and strings
^^^^^^^^^^^^^^^^^^^^

A ``char`` or ``char`` array doesn't accept a ``str`` anymore, also not as the value of a field. Use bytes, which
works in both versions:

.. code-block:: python

    cs.header(name="abcd")   # v5: TypeError: Cannot create char[4] from str, encode to bytes first
    cs.header(name=b"abcd")  # v4 and v5

    header.name = "abcd"
    bytes(header)            # v5: WriteError: Cannot write header.name: Expected bytes, got str, encode to bytes first

An ``int`` creates a single character: ``cs.char(0x41)`` is ``b"A"``. In v4 it gave 65 null bytes |bug|, so use
``b"A"`` in code that supports both versions.

Writing doesn't convert values
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

A value that is set as an attribute, or passed to ``cls.write()`` or ``cls.dumps()``, is written as it is. v4
converted some values while writing them, v5 raises a ``WriteError``:

.. code-block:: python

    # struct header { char c; uint8 values[2]; uint16 words[2]; };
    header.c = 0x41                 # v5: WriteError: Cannot write header.c: Expected bytes, got int
    header.values = b"\x01\x02"     # v5: WriteError: Cannot write header.values: Expected a list, got bytes
    cs.uint8[2].dumps(b"\x01\x02")  # v5: WriteError: Cannot write uint8[2]: Expected a list, got bytes

In v4, bytes only worked for arrays of a 1-byte type such as ``uint8``, because each byte became one entry |bug|.
For other arrays, e.g. ``uint16 words[2]``, bytes already failed in v4.

Convert the value first. These work in both versions:

.. code-block:: python

    header.c = b"A"
    header.values = [1, 2]                              # or list(b"\x01\x02"), a list with an entry for each byte
    header.words = cs.uint16[2](b"\x01\x00\x02\x00")    # parses the bytes, for an array of any type
    cs.uint8[2].dumps(list(b"\x01\x02"))

Values that are passed when a structure is created are converted, see below, so ``cs.header(values=b"\x01\x02")``
works in v5.

Creating values
^^^^^^^^^^^^^^^

A type creates a value like its Python base type does, and parses bytes and file-like objects. A structure or union
converts the values of its fields in the same way, so a field gets the same value as when you call its type yourself,
e.g. ``cs.header(values=b"\x01\x02").values`` and ``cs.uint8[2](b"\x01\x02")`` are both ``[1, 2]``:

.. list-table::
   :header-rows: 1

   * - Value
     - v4
     - v5
   * - ``cs.header(values=b"\x01\x02").values`` with ``uint8 values[2];``
     - ``b"\x01\x02"``, kept as it is
     - ``[1, 2]``, parsed
   * - ``cs.uint8[4]([1])``
     - ``[1]``
     - ``[1, 0, 0, 0]``, padded with default values
   * - ``cs.uint8[2]([1, 2, 3])``
     - ``[1, 2, 3]``, written as it is, moving the fields after it
     - ``ValueError``
   * - ``cs.header(values=b"\x01\x02\x03")``
     - kept as it is
     - ``ValueError``, more bytes than the field needs

The README has the full rules, in the section "Creating values".


Behaviour changes and bug fixes
-------------------------------

- Structures and unions no longer share nested structures and arrays between their default values.
  In v4, changing a nested default in one instance could change it in another. |bug|
- A plain integer can be written to an enum or flag field. In v4 this raised an ``AttributeError``. |bug|
- A ``wchar`` string can hold a lone surrogate. In v4 reading one raised a ``UnicodeDecodeError`` for the whole
  structure. |bug| The bytes are written back as they were stored.
- Structures are compiled on first use instead of during ``load``, which makes loading faster.
- ``hexdump()`` prints with colors by default. Pass ``pretty=False`` or set the ``NO_COLOR`` environment variable for
  the plain output of v4, e.g. when the output goes to a log file. ``output="string"`` and ``output="generator"``
  have no colors, unless you pass ``pretty=True``.
- Writing an array with fewer entries than its fixed size pads it with default values, also when the value was set
  as an attribute. In v4, an array of a fixed-size type, e.g. ``uint16 values[4]``, raised an ``ArraySizeError``,
  and an array of a dynamic-size type, e.g. ``uleb128 values[4]``, wrote only the given entries and moved the fields
  after it. |bug|
- ``cls.write()`` returns the number of bytes written, including padding and bit fields. In v4 it could return
  less, e.g. ``5`` for a 12-byte aligned structure with bit fields. |bug|


New in v5
---------

You don't need these to upgrade, but they can replace code you wrote yourself:

- ``cstruct(cdef)`` loads a definition directly, so ``cstruct().load(cdef)`` can be shortened.
  This already works since v4.6, so the shorter form is also fine in code that supports both versions:

  .. code-block:: python

      # Before
      cs = cstruct().load(cdef)
      cs = cstruct(endian=">").load(cdef)

      # After
      cs = cstruct(cdef)
      cs = cstruct(cdef, endian=">")

  The first positional argument is the definition, so pass ``endian`` and ``pointer`` as keywords.
  Code written for v4.5 or older, like ``cstruct(">")``, silently loaded ``">"`` as a definition and kept
  little-endian in v4.6 and v4.7. In v5 it raises a ``LexerError``.

- ``dissect.cstruct.declarative`` defines structures and unions as Python classes with type annotations.
  The classes are regular structures, so they can be read, written and used in C-like definitions:

  .. code-block:: python

      from dissect.cstruct.declarative import Struct, char, uint8, uint32

      # struct header { char magic[4]; uint32 size; uint8 data[size]; };
      class Header(Struct):
          magic: char[4]
          size: uint32
          data: uint8["size"]  # array sizes can refer to other fields

      header = Header(b"MZ\x00\x00\x02\x00\x00\x00\x01\x02")
      header.data  # [1, 2]

  See the README for bit fields, pointers, unions and more.

- ``asdict(obj)`` and ``asjson(obj)`` convert a structure to a dict or a JSON string, and ``JSONEncoder`` encodes
  structures inside other data with ``json.dumps()``.
- ``dumpstruct(obj, output="dict")`` or ``output="json"`` returns all fields with their offset, size and value.
- The endianness can be changed temporarily, for the whole ``cstruct`` instance or for a single call:

  .. code-block:: python

      with cs.big_endian():  # also cs.little_endian() and cs.endianness(">")
          header = cs.header(data)

      header = cs.header(data, endian=">")
      value = cs.uint32.dumps(1, endian=">")

  ``reads()``, ``read()``, ``write()`` and ``dumps()`` all accept the ``endian`` argument. It works for every type,
  including structures, unions and pointers. For a pointer it's also used when dereferencing, and
  ``ptr.dereference(endian=">")`` overrides it again.

  The ``endian`` arguments of ``cstruct()``, ``cs.endianness()`` and the methods above also accept ``"little"``,
  ``"big"`` and ``"network"``, next to ``"<"``, ``">"``, ``"!"``, ``"@"`` and ``"="``. v4 only accepted the single
  characters. Setting the attribute accepts the same values, e.g. ``cs.endian = "big"``, and raises a ``ValueError``
  for an invalid value. v4 stored any value in the attribute without checking it.

  The context managers change the instance itself until the ``with`` block ends, so everything else that uses
  the same instance in the meantime sees the other endianness too. For a parser that needs its own endianness
  for longer, use ``endian=`` or a copy of the instance, see ``cs.copy()`` below.

- ``cs.cdef()`` and ``cls.cdef()`` give the C definition of everything that's loaded, or of a single type.
  Constants are already filled in, so ``char name[MAX];`` becomes ``char name[4];``:

  .. code-block:: python

      >>> print(cs.header.cdef())
      struct header {
          uint32 magic;
          char name[4];
      };

- ``hexdump(data, autoskip=True)`` and ``dumpstruct(obj, autoskip=True)`` replace a run of lines with only null bytes
  with a single ``*``, after the first line of the run:

  .. code-block:: text

      00000000  61 61 61 61 61 61 61 61  61 61 61 61 61 61 61 61   aaaaaaaaaaaaaaaa
      00000010  00 00 00 00 00 00 00 00  00 00 00 00 00 00 00 00   ................
      *
      00000050  61 62                                              ab

- ``f16``, ``f32`` and ``f64`` unpack floats from bytes and ``pf16``, ``pf32`` and ``pf64`` pack them, like ``u32``
  and ``p32`` do for integers.
- Types and constants are attributes of the ``cstruct`` instance, so tab completion in IPython and similar shells
  shows them after ``cs.``.

- ``cs.copy()`` (or ``copy.copy(cs)``) gives a new ``cstruct`` instance with the same types, constants and
  endianness. Loading definitions into the copy, adding constants or changing its endianness doesn't affect the
  original. For example:

  - Extend a shared set of base definitions in different ways:

    .. code-block:: python

        base = cstruct(common_cdef)

        cs_32 = base.copy().load(defs_32)
        cs_64 = base.copy().load(defs_64)

  - Parse formats that can be either endianness, without changing a module-level instance that other parsers
    use at the same time. Make the copies once, when the module is imported, because each copy compiles its
    structures again on first use:

    .. code-block:: python

        c_fmt_le = cstruct(cdef)
        c_fmt_be = c_fmt_le.copy()
        c_fmt_be.endian = ">"

        class Parser:
            def __init__(self, fh):
                self.c_fmt = c_fmt_le if is_little_endian(fh) else c_fmt_be

    Setting ``c_fmt.endian`` on a shared instance instead would also change the endianness for every other
    ``Parser`` that is still reading.

  Enums and flags of a copy are separate classes, so their members don't compare equal to those of the original:
  ``c2.Color.RED == cs.Color.RED`` is ``False``. Compare with the enum of the same instance, or with the value,
  e.g. ``c2.Color.RED == cs.Color.RED.value``.

  In v4, ``copy.copy(cs)`` raised a ``RecursionError``.

- ``sizeof`` and ``offsetof`` in expressions accept a type name, e.g. ``sizeof(struct header *[4])``.
- ``sizeof(cls)`` and ``offsetof(cls, "field")`` can be imported from ``dissect.cstruct``, e.g.
  ``offsetof(cs.header, "name")``. ``offsetof`` of a bit field raises a ``ValueError``, like in C.
- ``dumps(obj)`` gives the bytes of an instance of any type, e.g. ``dumps(cs.uint16(1))`` is ``b"\x01\x00"``. It
  replaces the deprecated ``obj.dumps()``. ``bytes(obj)`` still only gives the bytes of structures and unions, like
  in v4.
- On Python 3.12 and newer, structures and unions support the buffer protocol, so e.g. ``fh.write(obj)`` works.

  For aligned structures (``load(..., align=True)``), ``fh.write(obj)`` and ``bytes(obj)`` align the fields as if the
  structure starts at offset 0, because they don't know where in the file it's written. Reading aligns on the
  position in the file. So if a structure starts at an offset that isn't a multiple of its alignment, write it with
  ``cls.write(fh, obj)``, which aligns on the position in the file like reading does:

  .. code-block:: python

      cs = cstruct().load("struct entry { uint8 len; char name[len]; uint32 value; };", align=True)
      obj = cs.entry(len=1, name=b"x", value=2)

      fh.seek(1)                  # the entry starts at offset 1, which isn't a multiple of 4
      cs.entry.write(fh, obj)     # reads back as value=2
      # fh.write(obj)             # reads back as value=0x200
