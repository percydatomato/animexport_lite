"""Asmik/Asmic LZSS variant used by AKI engine games (LZSS_0B).

Ported from VPW Studio (Helpers/AsmikLzss.cs, Zoinkity's Midwaydec code),
MIT licensed. See NOTICE file for the original copyright.

Container: 4-byte big-endian header.
  byte 0: 0x00 = compressed (anything else = raw data, no header semantics)
  bytes 0-2 (BE u32 & 0x00FFFFFF): decompressed size
Stream: 8-bit flag byte (LSB-first); flag=1 -> literal byte,
flag=0 -> 2-byte back-reference (12-bit ring offset, 4-bit length+3).
"""

import struct
from collections import defaultdict


def is_compressed(data: bytes) -> bool:
    return len(data) >= 4 and data[0] == 0x00


def stream_len(data: bytes) -> int:
    """Bytes an Asmik LZSS stream occupies (self-delimiting: the header
    carries the decompressed length). -1 when the bytes are not a stream."""
    if len(data) < 4 or data[0] != 0:
        return -1
    want = struct.unpack_from(">I", data, 0)[0] & 0x00FFFFFF
    if want == 0 or want > 0x00FFFFFF:
        return -1
    out, pos, command = 0, 4, 0
    while out < want:
        command >>= 1
        if command < 2:
            if pos >= len(data):
                return -1
            command = data[pos] | 0x0100
            pos += 1
        if command & 1:
            out += 1
            pos += 1
        else:
            if pos + 2 > len(data):
                return -1
            pos += 2
            out += (data[pos - 1] & 0x0F) + 3
    return pos


def decode(data: bytes) -> bytes:
    """Decode an Asmik LZSS stream. Returns raw data if not compressed."""
    if len(data) < 4 or data[0] != 0x00:
        return data
    file_length = struct.unpack_from(">I", data, 0)[0] & 0x00FFFFFF
    out = bytearray()
    pos = 4
    command = 0
    while len(out) < file_length:
        command >>= 1
        if command < 2:
            if pos >= len(data):
                break
            command = data[pos] | 0x0100
            pos += 1

        if command & 1:
            out.append(data[pos])
            pos += 1
        else:
            p = data[pos]        # position low
            l = data[pos + 1]    # length nibble + high position bits
            pos += 2
            p |= (l << 4) & 0x0F00
            l &= 0x0F
            p += 0x12
            p &= 0x0FFF

            # "funky correction": offset is relative to a 4KB ring window
            c = len(out) & 0x0FFF
            p -= c
            if p >= 0:
                p -= 0x1000
            p += len(out)

            for _ in range(l + 3):
                if p < 0:
                    out.append(0)
                else:
                    out.append(out[p])
                p += 1
    return bytes(out[:file_length])


MIN_MATCH = 3
MAX_MATCH = 18
WINDOW = 4095  # max encodable back-distance (see ring correction)


def encode(data: bytes, optimal: bool = False) -> bytes:
    """Compress with the Asmik LZSS variant.
    optimal=False: greedy with lazy lookahead.
    optimal=True : DP over match choices (exact min-item-count for this
    format; ~10x slower). decode(encode(x)) == x either way."""
    return _pack(_matches_dp(data) if optimal else _matches_greedy(data), data)


def _matches_greedy(data):
    n = len(data)
    items = []          # (byte,) literal  |  (dist, length) pair
    chains = defaultdict(list)

    def best_at(i):
        bl, bd = 0, 0
        if i + MIN_MATCH <= n:
            key = data[i:i + MIN_MATCH]
            for j in reversed(chains[key]):
                dist = i - j
                if dist <= 0:
                    continue
                if dist > WINDOW:
                    break
                l = MIN_MATCH
                while (l < MAX_MATCH and i + l < n
                       and data[j + l] == data[i + l]):
                    l += 1
                if l > bl:
                    bl, bd = l, dist
                    if l == MAX_MATCH:
                        break
        return bl, bd

    i = 0
    while i < n:
        bl, bd = best_at(i)
        if bl < MAX_MATCH and i + 1 < n:
            bl2, bd2 = best_at(i + 1)
            if bl2 > bl + 1:
                if i + MIN_MATCH <= n:
                    chains[data[i:i + MIN_MATCH]].append(i)
                items.append((data[i],))
                i += 1
                continue
        if bl >= MIN_MATCH:
            for k in range(i, min(i + bl, n - MIN_MATCH + 1)):
                chains[data[k:k + MIN_MATCH]].append(k)
            items.append((bd, bl))
            i += bl
        else:
            if i + MIN_MATCH <= n:
                chains[data[i:i + MIN_MATCH]].append(i)
            items.append((data[i],))
            i += 1
    return items


def _pack(items, data):
    out = bytearray(b"\x00" + (len(data) & 0xFFFFFF).to_bytes(3, "big"))
    outpos = 0
    for g in range(0, len(items), 8):
        group = items[g:g + 8]
        flag = 0
        body = bytearray()
        grouppos = 0
        for b, it in enumerate(group):
            if len(it) == 1:
                flag |= 1 << b
                body.append(it[0])
                grouppos += 1
            else:
                dist, length = it
                pos = outpos + grouppos
                q = ((pos & 0xFFF) - dist - 0x12) & 0xFFF
                body.append(q & 0xFF)
                body.append(((q >> 4) & 0xF0) | (length - MIN_MATCH))
                grouppos += length
        out.append(flag)
        out += body
        outpos += grouppos
    return bytes(out)


def _matches_dp(data):
    """Optimal parse: DP minimizing total BYTES (literal=1+1/8,
    pair=2+1/8; flag cost is per item). Returns items list."""
    n = len(data)
    chains = defaultdict(list)

    def best_at(i):
        bl, bd = 0, 0
        if i + MIN_MATCH <= n:
            key = data[i:i + MIN_MATCH]
            for j in reversed(chains[key]):
                dist = i - j
                if dist <= 0:
                    continue
                if dist > WINDOW:
                    break
                l = MIN_MATCH
                while (l < MAX_MATCH and i + l < n
                       and data[j + l] == data[i + l]):
                    l += 1
                if l > bl:
                    bl, bd = l, dist
                    if l == MAX_MATCH:
                        break
        return bl, bd

    # max match length + a valid dist per position (forward pass builds
    # the chains; DP then only needs max length because any shorter
    # prefix of that match is also valid at the same dist)
    maxlen = [0] * n
    bestdist = [0] * n
    for i in range(n):
        bl, bd = best_at(i)
        maxlen[i], bestdist[i] = bl, bd
        if i + MIN_MATCH <= n:
            chains[data[i:i + MIN_MATCH]].append(i)

    LIT, PAIR = 1.125, 2.125
    dp = [0.0] * (n + 1)
    choice = [None] * (n + 1)
    for i in range(n - 1, -1, -1):
        best = LIT + dp[i + 1]
        ch = ("lit", None)
        ml = maxlen[i]
        for l in range(MIN_MATCH, ml + 1):
            c = PAIR + dp[i + l]
            if c < best:
                best, ch = c, ("pair", l)
        dp[i], choice[i] = best, ch
    items = []
    i = 0
    while i < n:
        kind, l = choice[i]
        if kind == "lit":
            items.append((data[i],))
            i += 1
        else:
            items.append((bestdist[i], l))
            i += l
    return items
