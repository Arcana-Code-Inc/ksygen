"""Read the bytes of a data symbol from a relocatable object file (COFF x64, ELF64, Mach-O 64).

Only what the bit samples need: find a defined symbol, then read its bytes from its section
(zeros for a section without file data, such as .bss). Little-endian files only. Usage:

    python tools/object_bytes.py <object file> <symbol> <size>
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path


class ObjectError(Exception):
    pass


def symbol_bytes(data: bytes, name: str, size: int) -> bytes:
    if data[:4] == b"\x7fELF":
        return _elf(data, name, size)
    if data[:4] == b"\xcf\xfa\xed\xfe":
        return _macho(data, name, size)
    if data[:2] == b"\x64\x86":  # IMAGE_FILE_MACHINE_AMD64
        return _coff(data, name, size)
    raise ObjectError("not a COFF x64, ELF, or Mach-O 64 object file")


def _cstring(data: bytes, start: int) -> str:
    end = data.index(b"\0", start)
    return data[start:end].decode("utf-8", "replace")


def _slice(data: bytes, start: int, size: int) -> bytes:
    if start < 0 or start + size > len(data):
        raise ObjectError("the symbol's bytes are outside the file")
    return data[start : start + size]


def _coff(data: bytes, name: str, size: int) -> bytes:
    _, sections, _, symtab, nsyms, opt_size, _ = struct.unpack_from("<HHIIIHH", data, 0)
    strtab = symtab + nsyms * 18
    headers = []
    for i in range(sections):
        base = 20 + opt_size + i * 40
        raw_size, raw_ptr = struct.unpack_from("<II", data, base + 16)
        flags = struct.unpack_from("<I", data, base + 36)[0]
        headers.append((raw_size, raw_ptr, flags))
    i = 0
    while i < nsyms:
        base = symtab + i * 18
        short = data[base : base + 8]
        if short[:4] == b"\0\0\0\0":
            symbol = _cstring(data, strtab + struct.unpack_from("<I", short, 4)[0])
        else:
            symbol = short.rstrip(b"\0").decode("utf-8", "replace")
        value, section, _, _, aux = struct.unpack_from("<IhHBB", data, base + 8)
        if symbol == name and section > 0:
            raw_size, raw_ptr, flags = headers[section - 1]
            if flags & 0x80 or raw_ptr == 0:  # IMAGE_SCN_CNT_UNINITIALIZED_DATA
                return bytes(size)
            if value + size > raw_size:
                raise ObjectError(f"{name} runs past the end of its section")
            return _slice(data, raw_ptr + value, size)
        i += 1 + aux
    raise ObjectError(f"symbol {name} not found")


def _elf(data: bytes, name: str, size: int) -> bytes:
    if data[4] != 2 or data[5] != 1:
        raise ObjectError("only little-endian ELF64 is read")
    shoff = struct.unpack_from("<Q", data, 0x28)[0]
    shentsize, shnum = struct.unpack_from("<HH", data, 0x3A)
    sections = []
    for i in range(shnum):
        base = shoff + i * shentsize
        _, sh_type, _, _, offset, sh_size, link, _, _, entsize = struct.unpack_from(
            "<IIQQQQIIQQ", data, base
        )
        sections.append((sh_type, offset, sh_size, link, entsize))
    for sh_type, offset, sh_size, link, entsize in sections:
        if sh_type != 2:  # SHT_SYMTAB
            continue
        strtab = sections[link][1]
        for j in range(sh_size // (entsize or 24)):
            st_name, _, _, shndx, value, _ = struct.unpack_from("<IBBHQQ", data, offset + j * 24)
            if shndx == 0 or _cstring(data, strtab + st_name) != name:
                continue
            if shndx >= 0xFF00:  # SHN_COMMON and other special sections
                return bytes(size)
            target_type, target_offset, target_size, _, _ = sections[shndx]
            if target_type == 8:  # SHT_NOBITS
                return bytes(size)
            if value + size > target_size:
                raise ObjectError(f"{name} runs past the end of its section")
            return _slice(data, target_offset + value, size)
    raise ObjectError(f"symbol {name} not found")


def _macho(data: bytes, name: str, size: int) -> bytes:
    _, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IiiIIIII", data, 0)
    pos = 32
    sections: list[tuple[int, int, int, int]] = []  # addr, size, offset, flags
    symtab: tuple[int, int, int] | None = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, pos)
        if cmd == 0x19:  # LC_SEGMENT_64
            nsects = struct.unpack_from("<I", data, pos + 64)[0]
            for k in range(nsects):
                base = pos + 72 + k * 80
                addr, sect_size, offset = struct.unpack_from("<QQI", data, base + 32)
                flags = struct.unpack_from("<I", data, base + 64)[0]
                sections.append((addr, sect_size, offset, flags))
        elif cmd == 0x2:  # LC_SYMTAB
            symoff, nsyms, stroff, _ = struct.unpack_from("<IIII", data, pos + 8)
            symtab = (symoff, nsyms, stroff)
        pos += cmdsize
    if symtab is None:
        raise ObjectError("no symbol table")
    symoff, nsyms, stroff = symtab
    wanted = "_" + name
    for j in range(nsyms):
        strx, n_type, n_sect, _, value = struct.unpack_from("<IBBHQ", data, symoff + j * 16)
        if n_sect == 0 or n_type & 0x0E != 0x0E:  # N_SECT
            continue
        if _cstring(data, stroff + strx) != wanted:
            continue
        addr, sect_size, offset, flags = sections[n_sect - 1]
        if flags & 0xFF in (0x1, 0xC, 0x12):  # zero-fill sections
            return bytes(size)
        if value - addr + size > sect_size:
            raise ObjectError(f"{name} runs past the end of its section")
        return _slice(data, offset + value - addr, size)
    raise ObjectError(f"symbol {name} not found")


def main() -> int:
    if len(sys.argv) != 4:
        print(__doc__, file=sys.stderr)
        return 2
    path, name, size = sys.argv[1], sys.argv[2], int(sys.argv[3])
    try:
        print(symbol_bytes(Path(path).read_bytes(), name, size).hex())
    except (ObjectError, struct.error, ValueError, IndexError) as exc:
        print(f"{path}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
