"""AkiModel (head / face / body part meshes): parse, measure, and score.

Format (verified against No Mercy 0x001C: 8 + 34*8 + 32*3 = 376 B):
  header 8 B: scale, nverts|0x80, nfaces|0x80, influence,
              offset_x, offset_y, offset_z (s8), texture_size
  verts nverts x 8 B: x, y, z (s8), u, v (u8), nx, ny, nz (s8)
  faces nfaces x 3 B: a, b, c

Model space (the same convention the game's own renderer uses, and the one
Marty Monero's Anvil documents in aki/figure.js restPoint): a vertex sits at
(v + 16 * offset) * ((scale & 0x7f) + 1). UV bytes are texel coordinates in
a wrapping texture; Anvil reads them as (32*u + 64*size + 8.5) / 32, i.e.
u + 2*size + 0.265625, and wraps by the texture size.

The chin-box / likeness-cell scoring follows the method Anvil documents in
aki/transfer.js (chinBox, likenessCells, partUnlikeness, CHIN_SHARE,
LOOK_BONES): the CHIN region is the LOWER THIRD of the front-most head
mesh, and a part's likeness against a source is measured by projecting its
texels into 2-unit 3-D cells and comparing colours, with a 3-shell search.
This is an independent implementation from the documented method; the
Anvil source is reference only.
"""

struct_size = 8
VERTEX_SIZE = 8
FACE_SIZE = 3
OFFSET_UNIT = 16
CHIN_SHARE = 1 / 3
CELL = 2
SHELLS = 3


class Model:
    """One AkiModel file, decoded."""

    def __init__(self, data: bytes, fid: int = None):
        if len(data) < struct_size:
            raise ValueError(f"model too short ({len(data)} B)")
        self.fid = fid
        self.data = data
        self.scale = data[0]
        self.nverts = data[1] & 0x7F
        self.nfaces = data[2] & 0x7F
        self.influence = data[3]
        self.offsets = tuple(int.from_bytes(data[4 + i:5 + i], "big",
                                            signed=True) for i in range(3))
        self.texsize = data[7]
        need = struct_size + self.nverts * VERTEX_SIZE + self.nfaces * FACE_SIZE
        if len(data) < need:
            raise ValueError(f"model {fid} truncated: {len(data)} B < {need} B")
        self.verts = []
        for i in range(self.nverts):
            o = struct_size + i * VERTEX_SIZE
            x, y, z = (int.from_bytes(data[o + k:o + k + 1], "big", signed=True)
                       for k in range(3))
            u, v = data[o + 3], data[o + 4]
            nx, ny, nz = (int.from_bytes(data[o + 5 + k:o + 6 + k], "big",
                                         signed=True) for k in range(3))
            self.verts.append((x, y, z, u, v, nx, ny, nz))
        self.faces = []
        fo = struct_size + self.nverts * VERTEX_SIZE
        for i in range(self.nfaces):
            self.faces.append(tuple(data[fo + i * 3:fo + i * 3 + 3]))

    # ---- geometry ------------------------------------------------------
    @property
    def unit(self):
        return (self.scale & 0x7F) + 1

    def point(self, i):
        """Vertex i in model units (rest pose)."""
        x, y, z = self.verts[i][:3]
        s = self.unit
        return tuple((c + OFFSET_UNIT * o) * s
                     for c, o in zip((x, y, z), self.offsets))

    @property
    def positions(self):
        return [self.point(i) for i in range(self.nverts)]

    def box(self):
        pts = self.positions
        low = [min(p[a] for p in pts) for a in range(3)]
        high = [max(p[a] for p in pts) for a in range(3)]
        return low, high

    # ---- texture coverage ---------------------------------------------
    @staticmethod
    def texel(value: int, size: int) -> float:
        """A UV byte as a texel coordinate (wrapping texture)."""
        return (32 * value + 64 * size + 8 + 0.5) / 32

    def uv_texels(self, width: int, height: int):
        """[(col, row)] per vertex, in texel units (may exceed the tile)."""
        return [(self.texel(v[3], width), self.texel(v[4], height))
                for v in self.verts]

    def uv_range(self, width: int, height: int):
        """(min col, max col, min row, max row) over the mesh's UVs, and
        the same values folded into the tile (the rows/cols the game can
        actually sample)."""
        uv = self.uv_texels(width, height)
        cols = [c for c, _ in uv]
        rows = [r for _, r in uv]
        fcol = [c % width for c in cols]
        frow = [r % height for r in rows]
        return (min(cols), max(cols), min(rows), max(rows),
                min(fcol), max(fcol), min(frow), max(frow))

    def texel_points(self, width: int, height: int):
        """Yield (texel_index, x, y, z) for every texture pixel a face
        covers - barycentric inside the triangle, like the renderer.
        A texel is yielded once per face that covers it."""
        uv = self.uv_texels(width, height)
        pos = self.positions

        def fold(value, size):
            period = int(value // size)
            return value - period * size

        for a, b, c in self.faces:
            ax, ay = uv[a]
            bx, by = uv[b]
            cx, cy = uv[c]
            area = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
            if area == 0:
                continue
            for row in range(int(min(ay, by, cy)),
                             int(max(ay, by, cy)) + 1):
                for col in range(int(min(ax, bx, cx)),
                                 int(max(ax, bx, cx)) + 1):
                    w1 = (((bx - col - 0.5) * (cy - row - 0.5)
                           - (cx - col - 0.5) * (by - row - 0.5)) / area)
                    w2 = (((cx - col - 0.5) * (ay - row - 0.5)
                           - (ax - col - 0.5) * (cy - row - 0.5)) / area)
                    w3 = 1 - w1 - w2
                    if w1 < 0 or w2 < 0 or w3 < 0:
                        continue
                    x = (pos[a][0] * w1 + pos[b][0] * w2 + pos[c][0] * w3)
                    y = (pos[a][1] * w1 + pos[b][1] * w2 + pos[c][1] * w3)
                    z = (pos[a][2] * w1 + pos[b][2] * w2 + pos[c][2] * w3)
                    yield (int(fold(row, height)) * width
                           + int(fold(col, width)), x, y, z)

    def covered_rows(self, width: int, height: int):
        """Which texture rows this mesh samples (folded), as a set."""
        return {t[0] // width for t in self.texel_points(width, height)}

    def covered_cols(self, width: int, height: int):
        return {t[0] % width for t in self.texel_points(width, height)}


def chin_box(models):
    """Anvil's chinBox: the mesh holding the most-forward vertex is the
    face; the chin box is that mesh's bounds with the top of Y cut to the
    lower third. Returns (mesh, low, high) or None."""
    face, front = None, float("-inf")
    for m in models:
        for p in m.positions:
            if p[2] > front:
                front, face = p[2], m
    if face is None:
        return None
    low, high = face.box()
    return face, list(low), [high[0], low[1] + (high[1] - low[1]) * CHIN_SHARE,
                             high[2]]


def _cell_key(x, y, z):
    return ((x + 2048) * 4096 + (y + 2048)) * 4096 + (z + 2048)


def likeness_cells(model, rgba, width, height, box=None):
    """Average RGB per 2-unit cell for one part's texels (Anvil's
    likenessCells). rgba is the tile decoded to [(r,g,b,a), ...]; box, when
    given, keeps only the texels inside it (the chin region)."""
    cells = {}
    for tex, x, y, z in model.texel_points(width, height):
        c = rgba[tex]
        if c[3] < 128:
            continue
        if box and not _inside((x, y, z), box):
            continue
        k = _cell_key(int(x // CELL), int(y // CELL), int(z // CELL))
        cur = cells.get(k)
        if cur:
            cur[0] += c[0]
            cur[1] += c[1]
            cur[2] += c[2]
            cur[3] += 1
        else:
            cells[k] = [c[0], c[1], c[2], 1]
    for cell in cells.values():
        for a in range(3):
            cell[a] /= cell[3]
    return cells


def _inside(p, box):
    low, high = box[1], box[2]
    return all(low[a] <= p[a] <= high[a] for a in range(3))


def part_unlikeness(cells, to_box, from_box, model, rgba, width, height,
                    chin=None):
    """Anvil's partUnlikeness: project the candidate part's texels into the
    source's cell grid (scaled between the two bounding boxes) and sum the
    weighted RGB distance. Returns (sum, count); lower is more alike."""
    total, count = 0.0, 0
    seen = set()
    to_low, to_high = to_box
    fr_low, fr_high = from_box
    scales = [(to_high[a] - to_low[a]) / ((fr_high[a] - fr_low[a]) or 1) / CELL
              for a in range(3)]
    for tex, x, y, z in model.texel_points(width, height):
        if tex in seen or rgba[tex][3] < 128:
            continue
        if chin and not _inside((x, y, z), chin):
            continue
        seen.add(tex)
        hx = int(to_low[0] / CELL + (x - fr_low[0]) * scales[0])
        hy = int(to_low[1] / CELL + (y - fr_low[1]) * scales[1])
        hz = int(to_low[2] / CELL + (z - fr_low[2]) * scales[2])
        cell = cells.get(_cell_key(hx, hy, hz))
        shell = 1
        while cell is None and shell <= SHELLS:
            for dx in range(-shell, shell + 1):
                for dy in range(-shell, shell + 1):
                    for dz in range(-shell, shell + 1):
                        if max(abs(dx), abs(dy), abs(dz)) != shell:
                            continue
                        cell = cells.get(_cell_key(hx + dx, hy + dy, hz + dz))
                        if cell is not None:
                            break
                    if cell is not None:
                        break
                if cell is not None:
                    break
            shell += 1
        if cell is None:
            continue
        r, g, b = rgba[tex][:3]
        mean = (r + cell[0]) / 2
        total += (((2 + mean / 256) * (r - cell[0]) ** 2
                   + 4 * (g - cell[1]) ** 2
                   + (2 + (255 - mean) / 256) * (b - cell[2]) ** 2) ** 0.5) / 3
        count += 1
    return total, count
