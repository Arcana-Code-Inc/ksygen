"""Front ends: one per source language. Each turns source into the internal layout model.

A front end is a package under ``ksygen.frontends`` with an entry function that takes its
options and returns a :class:`ksygen.model.Module` (with the diagnostics about source
constructs inside it), or raises :class:`ksygen.diagnostics.KsygenError`.
"""

FRONTENDS = {
    "cpp": "ksygen.frontends.cpp",
}
