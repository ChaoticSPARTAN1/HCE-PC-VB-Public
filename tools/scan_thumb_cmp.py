#!/usr/bin/env python3
"""Find compare-with-constant instructions in one Thumb function of an ELF.

The available disassemblers can't read Thumb here, so this decodes the single
instruction form needed: CMP Rn, #imm8 is 00101 nnn iiiiiiii.
Usage: scan_thumb_cmp.py file.elf start_address end_address
"""
import struct
import sys

path, start, end = sys.argv[1], int(sys.argv[2], 0), int(sys.argv[3], 0)
with open(path, "rb") as f:
    head = f.read(52)
    phoff, phentsize, phnum = struct.unpack_from("<I", head, 28)[0], *struct.unpack_from("<HH", head, 42)
    for i in range(phnum):
        f.seek(phoff + i * phentsize)
        kind, offset, vaddr, _, filesz = struct.unpack("<IIIII", f.read(20))
        if kind == 1 and vaddr <= start < vaddr + filesz:
            f.seek(offset + start - vaddr)
            code = f.read(end - start)
            break
    else:
        sys.exit("address not in a loaded segment")

counts = {}
for at in range(0, len(code) - 1, 2):
    half = struct.unpack_from("<H", code, at)[0]
    if half >> 11 == 0b00101:
        value = half & 0xFF
        counts[value] = counts.get(value, 0) + 1
        print("0x%08x  cmp r%d, #%d" % (start + at, (half >> 8) & 7, value))
print("constants compared:", dict(sorted(counts.items())))
