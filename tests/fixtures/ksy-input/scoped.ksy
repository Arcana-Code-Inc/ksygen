# Nested types and enums, an import, and items the draft cannot follow.
meta:
  id: archive
  endian: le
  imports:
    - common/stamp
seq:
  - id: magic
    contents: [0x41, 0x52, 0x43, 0x48]
  - id: header
    type: header
  - id: entries
    type: entry
    repeat: expr
    repeat-expr: header.count
  - id: trailer
    type: header::trailer
  - id: extra
    type: stamp
  - id: optional_crc
    type: u4
    if: header.version >= 2
  - id: body
    type:
      switch-on: header.kind
      cases:
        'kind::file': entry
  - id: sized
    type: block(4)
  - id: samples
    type: f4
    repeat: eos
types:
  header:
    seq:
      - id: version
        type: u2
      - id: count
        type: u2
      - id: kind
        type: u1
        enum: kind
      - id: perms
        type: u1
        enum: permission
      - id: created_at
        type: u4
      - id: timestamp
        type: s8
      - id: crc32
        type: u4
    types:
      trailer:
        seq:
          - id: hash
            size: 32
          - id: checksum
            type: u2be
    enums:
      permission:
        1: read
        2: write
        4: execute
  entry:
    seq:
      - id: entry_id
        type: u4
      - id: name
        type: strz
        size: 16
        encoding: UTF-8
      - id: offset
        type: u8
      - id: reserved
        size: 4
  block:
    params:
      - id: n
        type: u1
    seq:
      - id: data
        size: n
enums:
  kind:
    0: none
    1: file
    2: folder
