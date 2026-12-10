# Comparison settings

[ArcanaDiff](https://www.arcanacode.co.jp/arcanadiff/) compares two binary files field by field through a `.ksy` template (Binary Template Compare, in ArcanaDiff Pro 1.3 and later). A settings file next to the template, `<name>.compare.yaml`, tells it how to match array items, what to ignore, and how to show values.

ksygen can write a first version of that file. It guesses from names and types, so **review it before you use it**. Every guess has a comment that says why.

```text
ksygen cpp save.h --target msvc-x64 --root SaveData -o save.ksy --compare-draft
ksygen compare-draft save.ksy -o save.compare.yaml
```

The first command writes the template and the settings together. The second works on any `.ksy`, also one that ksygen did not write.

## Example

```yaml inventory.ksy
meta:
  id: inventory
  endian: le
seq:
  - id: magic
    type: u4
  - id: saved_at
    type: u8
  - id: crc32
    type: u4
  - id: items
    type: item
    repeat: expr
    repeat-expr: 64
types:
  item:
    seq:
      - id: item_id
        type: u4
      - id: access
        type: u1
        enum: access
      - id: weight
        type: f4
enums:
  access:
    1: read
    2: write
    4: share
```

```text run
ksygen compare-draft inventory.ksy -o inventory.compare.yaml --tolerance 0.001
```

```yaml inventory.compare.yaml
# Draft comparison settings by ksygen 0.1.0 for inventory.ksy. Review every "guessed" line.
schema: arcanadiff-template-compare/1
keys:
  - path: $.items[*]
    fields: [item_id]  # guessed: the items have "item_id"
ignore:
  - $.saved_at  # guessed: a time stamp
  - $.crc32  # guessed: the name matches "crc*"
tolerance:
  - path: $.items[*].weight
    absolute: 0.001
display:
  - path: $.magic
    format: hex  # guessed: the name matches "magic"
  - path: $.saved_at
    format: unixTime  # guessed: a time stamp
  - path: $.crc32
    format: hex  # guessed: the name matches "crc*"
  - path: $.items[*].access
    format: flags  # guessed: access has only bit values
    enum: access
```

In a path, `$` is the root, `[*]` is every item of an array, and `**` is any number of levels.

## The guesses

### Keys

With a key, ArcanaDiff matches the items of an array by identity instead of by position, so an inserted item does not make every later item different.

An array of a user type gets a key if its items have a field named `id`, `*_id`, `guid`, `key`, or `name`, in this order of preference. If that field is itself a type, such as a GUID of four integers, all its values are the key (`id.a`, `id.b`, …).

`ksygen cpp --compare-draft` also knows which types a [type map](type-maps.md) marks with `key-candidate`, such as `FGuid`. An array of such a type is matched by all its values.

### Ignore

- Padding, if the template has any: `**.pad_*`.
- Pointers and the addresses of virtual function tables, in templates that ksygen wrote.
- Fields named `timestamp`, `*_time`, `*_at`, `checksum`, `crc*`, `hash`, `seed`, `reserved*`, or `unused*`.

Remove a line if the difference matters to you.

### Display

A field gets at most one format:

| Format | Fields |
| --- | --- |
| `flags` | Those with an enum of at least three values that are all powers of two |
| `unixTime` | `u4` and `u8` fields named `timestamp`, `*_time`, or `*_at` |
| `hex` | Integer fields named `magic`, `hash`, `crc*`, or `checksum` |

### Tolerance

None, unless you give `--tolerance <value>`. Then every `f4` and `f8` field gets it as an absolute tolerance.

## Limits of the draft

- Fields that are read only under a condition (`if`), whose type is chosen while reading (`switch-on`), or whose type has parameters are left out, with a [note](diagnostics.md#notes). `imports` are not read.
- A rule for a type that is used in more than 16 places, or that contains itself, is written once as `**.<field>`, which matches the field everywhere.
- The settings have more features than the draft uses, such as matching arrays by longest common subsequence and display names. ArcanaDiff's help describes them.
