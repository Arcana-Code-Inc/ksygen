"""The object-byte reader of the harness tools, on minimal object files built here."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from object_bytes import ObjectError, symbol_bytes

PAYLOAD = bytes(range(1, 17))


def coff() -> bytes:
    data_offset = 20 + 2 * 40
    text = b".text\0\0\0" + struct.pack("<IIIIIIHHI", 0, 0, 0, 0, 0, 0, 0, 0, 0x20)
    data = b".data\0\0\0" + struct.pack("<IIIIIIHHI", 0, 0, 24, data_offset, 0, 0, 0, 0, 0x40)
    raw = bytes(8) + PAYLOAD
    symtab = data_offset + len(raw)
    long_name = b"ksygen_sample_0"
    symbols = b"\0\0\0\0" + struct.pack("<I", 4) + struct.pack("<IhHBB", 8, 2, 0, 2, 0)
    symbols += b"short\0\0\0" + struct.pack("<IhHBB", 0, 2, 0, 3, 1) + bytes(18)  # one aux
    strings = struct.pack("<I", 4 + len(long_name) + 1) + long_name + b"\0"
    header = struct.pack("<HHIIIHH", 0x8664, 2, 0, symtab, 3, 0, 0)
    return header + text + data + raw + symbols + strings


def elf() -> bytes:
    raw = bytes(8) + PAYLOAD
    strtab = b"\0ksygen_sample_0\0"
    symtab = bytes(24) + struct.pack("<IBBHQQ", 1, 0x11, 0, 1, 8, 16)
    body_start = 64
    data_off = body_start
    sym_off = data_off + len(raw)
    str_off = sym_off + len(symtab)
    shoff = str_off + len(strtab)

    def sh(sh_type: int, offset: int, size: int, link: int = 0, entsize: int = 0) -> bytes:
        return struct.pack("<IIQQQQIIQQ", 0, sh_type, 0, 0, offset, size, link, 0, 1, entsize)

    sections = sh(0, 0, 0) + sh(1, data_off, len(raw)) + sh(2, sym_off, len(symtab), 3, 24)
    sections += sh(3, str_off, len(strtab))
    ident = b"\x7fELF" + bytes([2, 1, 1]) + bytes(9)
    header = ident + struct.pack("<HHIQQQIHHHHHH", 1, 62, 1, 0, 0, shoff, 0, 64, 0, 0, 64, 4, 0)
    return header + raw + symtab + strtab + sections


def macho() -> bytes:
    raw = bytes(8) + PAYLOAD
    strtab = b"\0_ksygen_sample_0\0"
    seg_size = 72 + 80
    sym_cmd_size = 24
    data_off = 32 + seg_size + sym_cmd_size
    sym_off = data_off + len(raw)
    str_off = sym_off + 16
    section = b"__data".ljust(16, b"\0") + b"__DATA".ljust(16, b"\0")
    section += struct.pack("<QQIIIIIIII", 0x100, len(raw), data_off, 3, 0, 0, 0, 0, 0, 0)
    segment = struct.pack("<II", 0x19, seg_size) + bytes(16)
    segment += struct.pack("<QQQQIIII", 0x100, len(raw), data_off, len(raw), 7, 7, 1, 0)
    symtab_cmd = struct.pack("<IIIIII", 0x2, sym_cmd_size, sym_off, 1, str_off, len(strtab))
    header = struct.pack("<IiiIIIII", 0xFEEDFACF, 0x0100000C, 0, 1, 2, seg_size + 24, 0, 0)
    symbol = struct.pack("<IBBHQ", 1, 0x0F, 1, 0, 0x108)
    return header + segment + section + symtab_cmd + raw + symbol + strtab


@pytest.mark.parametrize("make", [coff, elf, macho], ids=["coff", "elf", "macho"])
def test_reads_the_symbol_bytes(make: object) -> None:
    data = make()  # type: ignore[operator]
    assert symbol_bytes(data, "ksygen_sample_0", 16) == PAYLOAD
    with pytest.raises(ObjectError):
        symbol_bytes(data, "missing", 4)
    with pytest.raises(ObjectError):
        symbol_bytes(data, "ksygen_sample_0", 64)


def test_unknown_format() -> None:
    with pytest.raises(ObjectError):
        symbol_bytes(b"\0" * 64, "x", 1)
