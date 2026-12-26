#!/usr/bin/env python3
"""
Bump PT_TLS alignment in a static Android aarch64 executable to 64 bytes.

Why: bionic libc aborts at startup with
    executable's TLS segment is underaligned: alignment is 8, needs to be at least 64
for statically linked arm64 programs. lld emits p_align = 8 because the only TLS
object linked in (gwp_asan's thread locals, a weak symbol) has 8-byte alignment.
Aligning the segment down to 64 bytes satisfies the check; the 8-byte block stays
where it is, which is harmless because nothing in ffmpeg references it.

Usage: patch-elf-tls-align.py <elf> [align]
"""
import struct
import sys

PT_TLS = 7


def patch(path, align=64):
    with open(path, "r+b") as fh:
        data = bytearray(fh.read())
        if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
            raise SystemExit("not a little-endian ELF64 file")
        e_phoff = struct.unpack_from("<Q", data, 0x20)[0]
        e_phentsize = struct.unpack_from("<H", data, 0x36)[0]
        e_phnum = struct.unpack_from("<H", data, 0x38)[0]

        changed = False
        for i in range(e_phnum):
            off = e_phoff + i * e_phentsize
            if struct.unpack_from("<I", data, off)[0] != PT_TLS:
                continue
            p_vaddr = struct.unpack_from("<Q", data, off + 16)[0]
            p_paddr = struct.unpack_from("<Q", data, off + 24)[0]
            p_align = struct.unpack_from("<Q", data, off + 48)[0]
            if p_align >= align:
                print("TLS p_align already %d" % p_align)
                continue
            struct.pack_into("<Q", data, off + 16, p_vaddr & ~(align - 1))
            struct.pack_into("<Q", data, off + 24, p_paddr & ~(align - 1))
            struct.pack_into("<Q", data, off + 48, align)
            changed = True
            print("patched PT_TLS: align %d -> %d, vaddr 0x%x -> 0x%x"
                  % (p_align, align, p_vaddr, p_vaddr & ~(align - 1)))
        if not changed:
            fh.seek(0)
            fh.write(data)
        else:
            fh.seek(0)
            fh.write(data)
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    sys.exit(patch(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 64))
