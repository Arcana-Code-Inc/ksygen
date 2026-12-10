"""In-memory files for the C/C++ front end: the built-in headers, the probe header, and the
stubs of the type maps."""

from __future__ import annotations

from importlib import resources

from ksygen.datafiles import CombinedMaps, MapEntry, StlModel
from ksygen.diagnostics import fail

STL_SIZES_HEADER = "__ksygen_stl_sizes.h"
STL_STUB_FIELD = "__ksygen_bytes"
PROBE_HEADER = "__ksygen_probe.h"
PROBE_PREFIX = "__ksygen_"

# Facts the worker reads back from the parse: the pointer type and the signedness of wchar_t.
PROBE_TEXT = """\
/* ksygen probe: read back by the worker, never written to output. */
typedef void *__ksygen_pointer_t;
enum __ksygen_probe_values {
  __ksygen_wchar_signed = ((__WCHAR_TYPE__)-1 < 0) ? 1 : 0
};
"""


def builtin_headers(stl: StlModel) -> dict[str, str]:
    """The built-in C and C++ headers by include name, with the STL stubs sized by ``stl``."""
    folder = resources.files("ksygen") / "data" / "headers"
    headers: dict[str, str] = {STL_SIZES_HEADER: stl_sizes_header(stl)}
    for entry in folder.iterdir():
        if entry.is_file() and not entry.name.startswith("."):
            headers[entry.name] = entry.read_text(encoding="utf-8")
    return dict(sorted(headers.items()))


def stl_sizes_header(stl: StlModel) -> str:
    """The sizes and alignments that ``__ksygen_stl.h`` gives its stubs, as macros."""
    lines = [
        f"/* ksygen built-in header: the {stl.name} STL model "
        f"({stl.pointer_bits}-bit pointers), written from its STL file. */",
        "#ifndef KSYGEN_STL_SIZES",
        "#define KSYGEN_STL_SIZES",
        f"#if __SIZEOF_POINTER__ * 8 == {stl.pointer_bits}",
        "#define __KSYGEN_STL_DEFINED 1",
    ]
    for key, (size, align) in sorted(stl.types.items()):
        name = stl_macro_name(key)
        lines.append(f"#define __KSYGEN_STL_SIZE_{name} {size}")
        lines.append(f"#define __KSYGEN_STL_ALIGN_{name} {align}")
    lines += ["#else", "#define __KSYGEN_STL_DEFINED 0", "#endif", "#endif", ""]
    return "\n".join(lines)


def stl_macro_name(key: str) -> str:
    """``std::vector<bool>`` -> ``vector_bool``: the name ``__KSYGEN_STL_BODY`` takes."""
    return key.removeprefix("std::").replace("<", "_").replace(">", "")


# ---------------------------------------------------------------------------
# Type-map stubs

MAP_HEADER = "__ksygen_map.h"
MAP_SIZE_FIELD = "__ksygen_size"
MAP_VALUE_FIELD = "__ksygen_value"
MAP_ELEMENTS_FIELD = "__ksygen_elements"

# The C spelling of each primitive of a map entry; libclang checks the sizes against the target.
C_TYPES = {
    "u1": "unsigned char",
    "s1": "signed char",
    "u2": "unsigned short",
    "s2": "short",
    "u4": "unsigned int",
    "s4": "int",
    "u8": "unsigned long long",
    "s8": "long long",
    "f4": "float",
    "f8": "double",
}


def map_header(maps: CombinedMaps, c: bool) -> str:
    """The forced-include header of the type maps: each macro defined as empty, then a stub
    declaration of every entry with ``declare: true``, in an order where each entry comes after
    the entries its fields use. In C, entries with a namespace or template parameters cannot be
    written, so they are not declared."""
    lines = [
        f"/* ksygen type-map stubs, written from the type maps {', '.join(maps.names)}. */",
        "#ifndef KSYGEN_MAP_STUBS",
        "#define KSYGEN_MAP_STUBS",
    ]
    lines += [f"#define {macro}" for macro in maps.macros]
    if not c:
        lines += [
            "#if __cplusplus >= 201402L",
            "#define __KSYGEN_CONSTEXPR14 constexpr",
            "#else",
            "#define __KSYGEN_CONSTEXPR14",
            "#endif",
        ]
    done: set[str] = set()
    for key in sorted(maps.types):
        _declare(maps.types, key, c, done, lines)
    lines += ["#endif", ""]
    return "\n".join(lines)


def declarable(entry: MapEntry, c: bool) -> bool:
    if not entry.declare:
        return False
    return not c or ("::" not in entry.key and entry.template_params is None)


def _declare(
    entries: dict[str, MapEntry], key: str, c: bool, done: set[str], lines: list[str]
) -> None:
    entry = entries[key]
    if key in done or not declarable(entry, c):
        return
    done.add(key)
    members: list[str] = []
    for map_field in entry.fields:
        if map_field.ksy is not None:
            members.append(f"{C_TYPES[map_field.ksy]} {map_field.name};")
            continue
        assert map_field.type is not None
        used = entries[map_field.type]
        if used.kind == "ksy" and not declarable(used, c):
            assert used.ksy is not None
            members.append(f"{C_TYPES[used.ksy]} {map_field.name};")
            continue
        if not declarable(used, c):
            raise fail(
                "data-file",
                f"type {key}, field {map_field.name}: {used.key} is not declared by the maps "
                "(declare: false), so a stub of this type cannot be written",
                file=entry.label,
                line=entry.line,
            )
        _declare(entries, used.key, c, done, lines)
        members.append(f"{used.key if c else '::' + used.key} {map_field.name};")
    *scopes, name = key.split("::")
    body = _stub_body(entry, name, members, c)
    lines.append(f"/* {key}: {_comment(entry.label)}:{entry.line} */")
    body[0] = "".join(f"namespace {scope} {{ " for scope in scopes) + body[0]
    body[-1] += " }" * len(scopes)
    lines.extend(body)


def _stub_body(entry: MapEntry, name: str, members: list[str], c: bool) -> list[str]:
    align_kw = "_Alignas" if c else "alignas"
    head = _template_head(entry)
    if entry.kind == "ksy":
        assert entry.ksy is not None
        if head:
            return [f"{head}struct {name} {{", f"  {C_TYPES[entry.ksy]} {MAP_VALUE_FIELD};", "};"]
        return [f"typedef {C_TYPES[entry.ksy]} {name};"]
    if entry.kind == "opaque":
        bytes_field = f"  {align_kw}({entry.align}) unsigned char {STL_STUB_FIELD}[{entry.size}];"
        if c:
            return [f"typedef struct {name} {{", bytes_field, f"}} {name};"]
        return [f"{head}struct {name} {{", bytes_field, "};"]
    if entry.kind == "array":
        assert entry.element_param is not None and entry.count_param is not None
        element = f"T{entry.element_param}"
        index = "(unsigned long long i)"
        get = f"{{ return {MAP_ELEMENTS_FIELD}[i]; }}"
        return [
            f"{head}struct {name} {{",
            f"  {element} {MAP_ELEMENTS_FIELD}[T{entry.count_param}];",
            f"  __KSYGEN_CONSTEXPR14 {element} &operator[]{index} {get}",
            f"  constexpr const {element} &operator[]{index} const {get}",
            "};",
        ]
    body = [
        "  union {",
        "    struct {",
        *(f"      {member}" for member in members),
        "    };",
        f"    {align_kw}({entry.align}) unsigned char {MAP_SIZE_FIELD}[{entry.size}];",
        "  };",
    ]
    instance = f"{name}<>" if head else name
    message = (
        f"type {entry.key} of {_comment(entry.label)}: "
        f"the fields do not fit size {entry.size} and alignment {entry.align}"
    )
    if c:
        check = (
            f"_Static_assert(sizeof({name}) == {entry.size} && _Alignof({name}) == "
            f'{entry.align}, "{message}");'
        )
        return [f"typedef struct {name} {{", *body, f"}} {name};", check]
    check = (
        f"static_assert(sizeof({instance}) == {entry.size} && alignof({instance}) == "
        f'{entry.align}, "{message}");'
    )
    return [f"{head}struct {name} {{", *body, "};", check]


def _template_head(entry: MapEntry) -> str:
    """``template <...> `` for a class template entry: every parameter is a type, except the
    count of an array entry; the parameters after the ones an array entry needs default to
    ``void``, and those of other entries all do."""
    if entry.template_params is None:
        return ""
    required = -1
    if entry.kind == "array":
        assert entry.element_param is not None and entry.count_param is not None
        required = max(entry.element_param, entry.count_param)
    params = []
    for i in range(entry.template_params):
        if entry.kind == "array" and i == entry.count_param:
            params.append(f"unsigned long long T{i}")
        else:
            params.append(f"class T{i}" + (" = void" if i > required else ""))
    return f"template <{', '.join(params)}> "


def _comment(label: str) -> str:
    return label.replace("\\", "/").replace('"', "").replace("*/", "")
