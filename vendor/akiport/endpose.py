"""Phase 13f: suggest an animation's END-STATE code from its actual final
pose, instead of guessing or copying the target move's code.

Frame layout (krayzie2k99's 'Animation Breakdown' sheet, read-only):
26 fields at fixed offsets inside the 0x62-byte frame, each 3 or 4 bytes
(3-byte rotations, 2-byte movements plus padding):
  0x00 Crotch (pelvis/root), 0x04 Overall Movement, 0x08 Lower Ab,
  0x0C Lower Ab Movement, 0x0F Upper Body, 0x13 Upper Body Movement,
  0x16 Neck, 0x1A Head, 0x1E Lower Left Leg, 0x22 Upper Left Leg,
  0x26 Left Leg Movement, 0x29 Left Foot, 0x2D Left Hand,
  0x31 Left Fingers, 0x35 Lower Left Arm, 0x39 Upper Left Arm,
  0x3D Left Arm Movement, 0x40 Lower Right Leg, 0x44 Upper Right Leg,
  0x48 Right Leg Movement, 0x4B Right Foot, 0x4F Lower Right Arm,
  0x53 Right Hand, 0x57 Right Fingers, 0x5B Upper Right Arm,
  0x5F Right Arm Movement.
Distance = weighted mean of per-field differences, normalised to 0..1.
End-state selection (suggest/decide) uses _dist_pose, which decodes each
field into its components - 4-byte fields are packed 12/8/12 (pivot X /
rotation / pivot Z), 3-byte fields are plain 8/8/8 X/Y/Z bytes - and
compares each component as a circular difference mod 2**bits
(normalised to 0..1), averaged over the field's three components, then
weighted with the field's weight. _dist keeps the historical
whole-integer metric (one circular difference per field mod 2**(8*size),
where the top byte dominates): movemap.seq_dist and rvmoves call it
directly and their thresholds are tuned to it, so it stays untouched.
The root/pelvis (Crotch) and the overall-movement fields carry the
highest weight (height + facing live there), the 'Movement' fields next,
the limb rotations least.
"""
FIELDS = [
    (0x00, 4, 8.0, "Crotch"), (0x04, 4, 8.0, "OverallMove"),
    (0x08, 4, 1.0, "LowerAb"), (0x0C, 3, 3.0, "LowerAbMove"),
    (0x0F, 4, 1.0, "UpperBody"), (0x13, 3, 3.0, "UpperBodyMove"),
    (0x16, 4, 1.0, "Neck"), (0x1A, 4, 1.0, "Head"),
    (0x1E, 4, 1.0, "LowerLeftLeg"), (0x22, 4, 1.0, "UpperLeftLeg"),
    (0x26, 3, 3.0, "LeftLegMove"), (0x29, 4, 1.0, "LeftFoot"),
    (0x2D, 4, 1.0, "LeftHand"), (0x31, 4, 1.0, "LeftFingers"),
    (0x35, 4, 1.0, "LowerLeftArm"), (0x39, 4, 1.0, "UpperLeftArm"),
    (0x3D, 3, 3.0, "LeftArmMove"), (0x40, 4, 1.0, "LowerRightLeg"),
    (0x44, 4, 1.0, "UpperRightLeg"), (0x48, 3, 3.0, "RightLegMove"),
    (0x4B, 4, 1.0, "RightFoot"), (0x4F, 4, 1.0, "LowerRightArm"),
    (0x53, 4, 1.0, "RightHand"), (0x57, 4, 1.0, "RightFingers"),
    (0x5B, 4, 1.0, "UpperRightArm"), (0x5F, 3, 3.0, "RightArmMove"),
]
FRAME = 0x62
K = 12              # nearest neighbours considered
MARGIN = 0.75       # best code must be 25% closer than the runner-up
VOTES = 7           # ...and hold at least this many of the K neighbours


def final_frame(data):
    """Last whole frame of a decoded animation, or None."""
    nf = (len(data) - 4) // FRAME
    if nf < 1:
        return None
    return data[4 + (nf - 1) * FRAME: 4 + nf * FRAME]


def _fields(frame):
    out = []
    for off, size, _w, _n in FIELDS:
        out.append(int.from_bytes(frame[off:off + size], "big"))
    return out


def _components(size, value):
    """Decode a packed field into its components: 4-byte fields are
    12/8/12 (pivot X / rotation / pivot Z), 3-byte fields are plain
    8/8/8 X/Y/Z bytes."""
    if size == 4:
        return ((value >> 20) & 0xFFF, (value >> 12) & 0xFF,
                value & 0xFFF)
    if size == 3:
        return ((value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF)
    raise ValueError(f"field size {size}")


def _dist(a, b):
    """The historical whole-integer metric: each field as ONE big-endian
    integer, one circular difference mod 2**(8*size) - pivot X dominates
    in a 4-byte field, X in a 3-byte field. movemap.seq_dist and rvmoves call
    this directly and their thresholds are tuned to it, so it stays
    untouched; end-state selection uses _dist_pose instead."""
    tot = wsum = 0.0
    for (off, size, w, _n), x, y in zip(FIELDS, a, b):
        mod = 1 << (8 * size)
        d = abs(x - y) % mod
        d = min(d, mod - d) / (mod / 2.0)
        tot += w * d
        wsum += w
    return tot / wsum


def _dist_pose(a, b):
    """Component-wise pose distance for END-STATE SELECTION (suggest/
    decide): each field is decoded with _components (4-byte fields
    12/8/12, 3-byte fields 8/8/8) and each component is compared as a
    circular difference mod 2**bits, normalised to 0..1 (the same
    min(d, mod-d)/(mod/2) rule as _dist), so rotation and pivot Z count
    instead of the top byte dominating; the component differences are
    averaged over the field, then weighted with the field's weight."""
    tot = wsum = 0.0
    for (off, size, w, _n), x, y in zip(FIELDS, a, b):
        bits = (12, 8, 12) if size == 4 else (8, 8, 8)
        comp = 0.0
        for xa, ya, nbits in zip(_components(size, x),
                                  _components(size, y), bits):
            mod = 1 << nbits
            d = abs(xa - ya) % mod
            comp += min(d, mod - d) / (mod / 2.0)
        tot += w * comp / 3.0
        wsum += w
    return tot / wsum


def build_reference(proj):
    """[(end_state code, field tuple)] over the ROM's readable raw
    animations (their own header code as the label)."""
    ref = []
    for fid, v in proj.ftdb.items():
        if v.file_type != "AkiAnimation" or (proj.filetable.entry(fid).raw & 1):
            continue
        try:
            d = proj.read_file(fid)
        except Exception:
            continue
        if len(d) < 4 + FRAME:
            continue
        ff = final_frame(d)
        if ff is None:
            continue
        ref.append((d[0] << 8 | d[1], tuple(_fields(ff))))
    return ref


def suggest(frame, ref, exclude=None, k=K):
    """Top candidate codes for a final frame: [(code, distance, votes)]."""
    q = tuple(_fields(frame))
    scored = []
    for code, f in ref:
        if exclude is not None and f == exclude:
            continue
        scored.append((_dist_pose(q, f), code))
    scored.sort()
    near = scored[:k]
    votes = {}
    best = {}
    for d, code in near:
        votes[code] = votes.get(code, 0) + 1
        best[code] = min(best.get(code, 9e9), d)
    ranked = sorted(best, key=lambda c: best[c])
    return [(c, best[c], votes[c]) for c in ranked[:3]], near


def decide(frame, ref, k=K, margin=MARGIN, votes=VOTES):
    """(code | None, reason, top3). Accept only when the best code is
    clearly ahead: at least `margin` times the runner-up distance AND a
    majority of the k nearest neighbours."""
    top3, near = suggest(frame, ref, k=k)
    if not top3:
        return None, "no reference frames", top3
    best_c, best_d, best_v = top3[0]
    if len(top3) == 1:
        return best_c, f"single candidate {best_d:.4f}", top3
    second_d = top3[1][1]
    if best_d <= margin * second_d and best_v >= votes:
        return best_c, (f"pose match {best_d:.4f} vs runner-up "
                        f"{second_d:.4f} (margin {margin}), "
                        f"{best_v}/{k} nearest votes"), top3
    return None, (f"pose not clearly ahead: best {best_c:04X} "
                  f"{best_d:.4f} vs {top3[1][0]:04X} {second_d:.4f}, "
                  f"votes {best_v}/{k}"), top3
