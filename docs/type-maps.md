# Type maps and presets

Headers of game engines and large frameworks are hard to parse outside their own build. A **type map** stands in for them: it lists types with their fields, size, and alignment, and the macros to blank out. ksygen then parses your header without the engine's headers.

A **preset** is a type map that comes with ksygen. `ksygen presets` lists them.

```text
ksygen cpp PlayerSave.h --preset ue5 --target msvc-x64 --root FPlayerSave -o player_save.ksy
ksygen cpp save.h --map engine.yaml --target msvc-x64 --root SaveData -o save.ksy
```

Both options can be repeated. Presets come first and maps after them, each in the order given. A later entry replaces an earlier one with the same name.

## Unreal Engine 5: `--preset ue5`

For structs that use Unreal Engine 5 types and are written **as memory**, for example with `FMemory::Memcpy` or a raw `Serialize(&Header, sizeof(Header))`. It is not for `.sav` files written by `USaveGame`, or for `FArchive <<`, which write field by field.

| Type | In the template | Size / alignment |
| --- | --- | --- |
| `int8` … `int64`, `uint8` … `uint64` | `s1` … `s8`, `u1` … `u8` | |
| `FVector`, `FVector3d` | `x`, `y`, `z` as `f8` | 24 / 8 |
| `FVector2D` | `x`, `y` as `f8` | 16 / 8 |
| `FVector4`, `FQuat` | `x`, `y`, `z`, `w` as `f8` | 32 / 16 |
| `FRotator` | `pitch`, `yaw`, `roll` as `f8` | 24 / 8 |
| `FVector3f` | `x`, `y`, `z` as `f4` | 12 / 4 |
| `FVector2f` | `x`, `y` as `f4` | 8 / 4 |
| `FVector4f`, `FQuat4f` | `x`, `y`, `z`, `w` as `f4` | 16 / 16 |
| `FRotator3f` | `pitch`, `yaw`, `roll` as `f4` | 12 / 4 |
| `FIntPoint`, `FIntVector` | `x`, `y` (`z`) as `s4` | 8 / 4, 12 / 4 |
| `FColor` | `b`, `g`, `r`, `a` as `u1` | 4 / 4 |
| `FLinearColor` | `r`, `g`, `b`, `a` as `f4` | 16 / 4 |
| `FGuid` | `a`, `b`, `c`, `d` as `u4` | 16 / 4 |
| `FName` | `comparison_index`, `number` as `u4`, with a warning: these are indexes into a table of the running program, not the text. Editor builds have 12 bytes | 8 / 4 |
| `FTransform`, `FTransform3f` | Bytes | 96 / 16, 48 / 16 |
| `FString`, `TArray` | Bytes: a pointer and counts | 16 / 8 |
| `TMap`, `TSet` | Bytes: pointers and counts | 80 / 8 |
| `TStaticArray<T, N>` | As `T[N]` | |

- The sizes are those of game builds for Windows x64 with large world coordinates (`double` vectors), which Unreal Engine 5 has by default. There is no preset for Unreal Engine 4.
- The macros `UCLASS`, `USTRUCT`, `UENUM`, `UPROPERTY`, `UFUNCTION`, `UMETA`, `GENERATED_BODY`, and `GENERATED_USTRUCT_BODY` are blanked, and so is every `<MODULE>_API`.
- `CoreMinimal.h` and `*.generated.h` are read as empty files.

Other engine types need a map of your own, next to the preset. If your engine version differs, override the entry the same way.

## Write a type map

```yaml engine.yaml
schema: ksygen-types/1
name: engine
description: Types of our engine
macros:
  - PROPERTY(...)
macro-patterns:
  - "[A-Z]+_API"
stub-includes:
  - "engine/*.h"
types:
  int32: { ksy: s4 }
  math::Vec3:
    fields:
      - { name: X, ksy: f4 }
      - { name: Y, ksy: f4 }
      - { name: Z, ksy: f4 }
    size: 12
    align: 4
  Bounds:
    fields:
      - { name: Min, type: math::Vec3 }
      - { name: Max, type: math::Vec3 }
    size: 24
    align: 4
  AssetId:
    fields: [{ name: High, ksy: u8 }, { name: Low, ksy: u8 }]
    size: 16
    align: 8
    key-candidate: true
  NameRef:
    fields: [{ name: Index, ksy: u4 }]
    size: 4
    align: 4
    warn: NameRef is an index into the name table; the text is not in the data
  List:
    template-params: 1
    opaque: { size: 16, align: 8 }
    todo: List holds a pointer and a count; the elements are elsewhere
  FixedList:
    template-params: 2
    array: { element-param: 0, count-param: 1 }
```

```cpp level.h
#include "engine/core.h"

struct ENGINE_API Level {
    PROPERTY(Saved) AssetId Asset;
    PROPERTY(Saved) int32 Seed;
    PROPERTY(Saved) NameRef Title;
    PROPERTY(Saved) Bounds Area;
    PROPERTY(Saved) List<int32> Links;
    PROPERTY(Saved) FixedList<math::Vec3, 4> Corners;
};
```

```text run
ksygen cpp level.h --map engine.yaml --target msvc-x64 --root Level -o level.ksy
```

```yaml level.ksy
  # TODO(opaque): List holds a pointer and a count; the elements are elsewhere
  - id: links
    size: 16
    doc: level.h:8
    -orig-id: Links
    -ksygen-role: opaque
  - id: corners
    type: vec3
    repeat: expr
    repeat-expr: 4
    doc: level.h:9; FixedList<math::Vec3, 4>
    -orig-id: Corners
```

### Top level

| Key | Meaning |
| --- | --- |
| `schema` | `ksygen-types/1`. Must be the first key |
| `name` | The map's name |
| `description` | Optional |
| `macros` | Macros defined as empty: `NAME`, or `NAME(...)` for one with arguments |
| `macro-patterns` | Regular expressions. Every identifier in your headers that matches one as a whole is defined as empty |
| `stub-includes` | Names of includes, with `*` and `?`, that are read as empty files |
| `types` | The types, by qualified name (`math::Vec3`). For a class template, the name without arguments |

### A type

Each type has exactly one of these:

| Key | Meaning |
| --- | --- |
| `ksy` | The type is a plain value: `u1`, `u2`, `u4`, `u8`, `s1`, `s2`, `s4`, `s8`, `f4`, or `f8` |
| `fields`, with `size` and `align` | The type has these fields, in order. Each has a `name` and either `ksy` or `type` (another type of the maps) |
| `opaque: { size, align }` | The type is kept as bytes. `todo` gives the text of the comment |
| `array: { element-param, count-param }` | A class template that is laid out like `T[N]`. The numbers say which template arguments are `T` and `N`, starting at 0 |

And optionally:

| Key | Meaning |
| --- | --- |
| `template-params` | The type is a class template with this many parameters |
| `warn` | A warning wherever the type is used |
| `key-candidate` | `true`: the type identifies things, so `ksygen cpp --compare-draft` [uses it to match array items](comparison-draft.md#keys) |
| `declare` | `false`: your headers declare the type themselves, and the entry only changes how it is written. Default: `true` |

- Unknown keys are errors, so that typing mistakes do not pass silently.
- The fields are placed as a compiler places them, each at the next offset that its alignment allows. `size` may be larger than they need; the rest is padding. An entry whose fields do not fit `size` and `align` is an error.
- Types in namespace `std` cannot be mapped; see below.

Get the sizes from the engine itself, by compiling `sizeof(T)` and `alignof(T)` in a project that uses it.

## The standard library

ksygen has its own minimal versions of these headers, and reads them instead of the ones on your machine:

- C: `stdint.h`, `stddef.h`, `stdbool.h`, `limits.h`, `float.h`, `uchar.h`, `wchar.h`
- C++: `cstdint`, `cstddef`, `climits`, `cfloat`, `cuchar`, `cwchar`, `cstring`, `array`, `utility`, `optional`, `string`, `string_view`, `vector`, `deque`, `list`, `map`, `set`, `unordered_map`, `unordered_set`, `memory`

They declare types only, not functions. An include of another standard header is a `missing-include` error; see [Headers that include other headers](usage.md#headers-that-include-other-headers).

`std::array`, `std::pair`, and `std::optional` are read exactly. Other classes, such as `std::string` and `std::vector`, hold pointers, so their contents are not in the file. They are kept as bytes, so that the members after them stay in place.

How many bytes depends on the library. ksygen knows the sizes of release builds with the default allocator for three libraries, and the target chooses one. `--stl msvc|libstdc++|libc++` chooses another. Every use is reported with the assumed size, as an `stl-container` warning.

Debug builds of MSVC have larger containers. For those sizes, read the real headers with `--system-headers -D _DEBUG -D _ITERATOR_DEBUG_LEVEL=2`. (See [Usage](usage.md#headers-that-include-other-headers) if that stops with `STL1000`.)
