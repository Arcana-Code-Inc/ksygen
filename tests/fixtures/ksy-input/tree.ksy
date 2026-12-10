# A recursive type: paths cannot be listed, so each rule is written once as a pattern.
meta:
  id: tree
  endian: le
seq:
  - id: top
    type: node
types:
  node:
    seq:
      - id: node_id
        type: u4
      - id: saved_at
        type: u8
      - id: child_count
        type: u1
      - id: children
        type: node
        repeat: expr
        repeat-expr: child_count
