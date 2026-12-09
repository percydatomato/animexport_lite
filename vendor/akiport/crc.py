"""N64 checksum (VPW Studio Z64Rom.cs port) + CIC detection.

AKI games store the checksum pair at 0x10-0x17 (NOT the standard
0x20-0x27, which AKI overwrote with the internal name). Slow algorithm,
covers ROM 0x1000..0x101000 only.
"""

import zlib

SEED_6102 = 0xF8CA4DDC
SEED_6105 = 0xDF26F436

CIC_CRC32 = {
    0x6170A4A1: 6101, 0x90BB6CB5: 6102, 0x0B050EE0: 6103,
    0x98BC2C86: 6105, 0xACC8580A: 6106,
}

M = 0xFFFFFFFF


def detect_cic(data: bytes) -> int:
    return CIC_CRC32.get(zlib.crc32(data[0x40:0x1000]) & M, 6102)


def checksums(data: bytes, cic: int = 6102):
    seed = SEED_6105 if cic == 6105 else SEED_6102
    t1 = t2 = t3 = t4 = t5 = t6 = seed
    for off in range(0x1000, 0x101000, 4):
        d = int.from_bytes(data[off:off + 4], "big")
        if t6 + d > M:
            t4 = (t4 + 1) & M
        t6 = (t6 + d) & M
        t3 ^= d
        r = (((d << (d & 0x1F)) | (d >> (32 - (d & 0x1F)))) if (d & 0x1F)
             else d) & M
        t5 = (t5 + r) & M
        if t2 > d:
            t2 ^= r
        else:
            t2 ^= t6 ^ d
        if cic == 6105:
            o = 0x750 + (off & 0xFF)
            t1 = (t1 + (int.from_bytes(data[o:o + 4], "big") ^ d)) & M
        else:
            t1 = (t1 + (t5 ^ d)) & M
    return (t6 ^ t4 ^ t3) & M, (t5 ^ t2 ^ t1) & M


def fix_checksums(data: bytearray) -> tuple:
    cic = detect_cic(bytes(data))
    c1, c2 = checksums(bytes(data), cic)
    data[0x10:0x14] = c1.to_bytes(4, "big")
    data[0x14:0x18] = c2.to_bytes(4, "big")
    return c1, c2
