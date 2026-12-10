# One type reached through 24 paths (a pattern) next to items reached once (concrete paths).
meta:
  id: shared
  endian: le
seq:
  - id: first
    type: quad
  - id: second
    type: quad
  - id: third
    type: quad
  - id: hash
    type: u4
types:
  quad:
    seq:
      - id: a
        type: pair
      - id: b
        type: pair
      - id: c
        type: pair
      - id: d
        type: pair
  pair:
    seq:
      - id: lo
        type: stamp
      - id: hi
        type: stamp
  stamp:
    seq:
      - id: updated_at
        type: u8
      - id: magic
        type: u2
