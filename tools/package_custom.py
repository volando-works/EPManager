"""Our own 3D models of packages that the KiCad library lacks (PLCC for now).

The model is built by code straight into GLB (millimetres, Z up, as in KiCad), then
render_packages.py renders it the same way as the KiCad models. No third-party libraries.

Dimensions follow JEDEC MS-018 (PLCC, 1.27 mm pitch): an 11.5 mm body for 28 pins, 16.6 mm for 44;
J-leads come out of the sides and bend under the body.
"""
import json
import math
import struct
from pathlib import Path

# picture name → number of pins
CUSTOM: dict[str, int] = {"plcc-28": 28, "plcc-44": 44}

PITCH = 1.27
BODY = (0.02, 0.02, 0.022)      # black plastic
DIMPLE = (0.07, 0.07, 0.075)    # pin 1 mark: a dimple on the top
METAL = (0.8, 0.8, 0.78)        # leads (the renderer turns light, unsaturated colours into metal)


class Mesh:
    def __init__(self) -> None:
        self.pos: list[tuple[float, float, float]] = []
        self.nrm: list[tuple[float, float, float]] = []
        self.idx: list[int] = []

    def quad(self, a, b, c, d, na, nb=None, nc=None, nd=None) -> None:
        """A quad a-b-c-d (counter-clockwise when seen from the side of the normal)."""
        i = len(self.pos)
        self.pos += [a, b, c, d]
        self.nrm += [na, nb or na, nc or na, nd or na]
        self.idx += [i, i + 1, i + 2, i, i + 2, i + 3]

    def poly(self, pts, n) -> None:
        """A convex polygon as a triangle fan."""
        i = len(self.pos)
        self.pos += pts
        self.nrm += [n] * len(pts)
        for k in range(1, len(pts) - 1):
            self.idx += [i, i + k, i + k + 1]


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(v):
    ln = math.sqrt(sum(x * x for x in v)) or 1.0
    return (v[0] / ln, v[1] / ln, v[2] / ln)


def _outline(h: float, chamfers: tuple[float, float, float, float]) -> list[tuple[float, float]]:
    """A square with half-side h and chamfered corners (counter-clockwise, from the corner (+h, -h))."""
    c0, c1, c2, c3 = chamfers  # corners: (+,-), (+,+), (-,+), (-,-)
    return [(h, -h + c0), (h, h - c1), (h - c1, h), (-h + c2, h), (-h, h - c2), (-h, -h + c3), (-h + c3, -h), (h - c0, -h)]


def _body(m: Mesh, b: float, z0: float, z1: float, z2: float, z3: float) -> None:
    """The body: narrows at the bottom, straight walls in the middle, a bevel up to the top.
    The pin 1 corner (-x, +y) has a bigger chamfer, like a real PLCC."""
    def ch(h):
        k = b - h
        return (0.9 - k * 0.4, 0.9 - k * 0.4, 1.6 - k * 0.4, 0.9 - k * 0.4)
    rings = [(z0, b - 0.25), (z1, b), (z2, b), (z3, b - 0.4)]
    loops = [[(x, y, z) for x, y in _outline(h, ch(h))] for z, h in rings]
    for lo, hi in zip(loops, loops[1:]):
        for i in range(8):
            a, bb, c, d = lo[i], lo[(i + 1) % 8], hi[(i + 1) % 8], hi[i]
            n = _unit(_cross(_sub(bb, a), _sub(d, a)))
            m.quad(a, bb, c, d, n)
    m.poly(loops[-1], (0.0, 0.0, 1.0))
    m.poly(loops[0][::-1], (0.0, 0.0, -1.0))


def _disk(m: Mesh, cx: float, cy: float, z: float, r: float, seg: int = 40) -> None:
    pts = [(cx + r * math.cos(2 * math.pi * i / seg), cy + r * math.sin(2 * math.pi * i / seg), z) for i in range(seg)]
    m.poly(pts, (0.0, 0.0, 1.0))


def _lead_path(b: float, zl: float, t: float) -> list[tuple[float, float, float, float]]:
    """The centre line of a J-lead in its plane (u: outwards from the wall, z): points (u, z, du, dz)."""
    pts = []
    def line(u0, z0, u1, z1, n=2):
        du, dz = u1 - u0, z1 - z0
        ln = math.hypot(du, dz)
        for i in range(n):
            f = i / (n - 1)
            pts.append((u0 + du * f, z0 + dz * f, du / ln, dz / ln))
    def arc(cu, cz, r, a0, a1, n=12):
        # angle a: the point (cu + r cos a, cz + r sin a); the direction follows the change of the angle
        s = 1 if a1 > a0 else -1
        for i in range(n):
            a = a0 + (a1 - a0) * i / (n - 1)
            pts.append((cu + r * math.cos(a), cz + r * math.sin(a), -s * math.sin(a), s * math.cos(a)))
    ux = b + 0.35          # the vertical part of the lead
    rb, rj = 0.35, 0.4     # bend radius at the top and of the "J" at the bottom
    zc = t / 2 + rj
    line(b - 0.3, zl, ux - rb, zl)
    arc(ux - rb, zl - rb, rb, math.pi / 2, 0.0)
    line(ux, zl - rb, ux, zc)
    arc(ux - rj, zc, rj, 0.0, -math.pi)
    line(ux - 2 * rj, zc, ux - 2 * rj, zc + 0.15)
    out = [pts[0]]
    for p in pts[1:]:  # drop repeated points at the joints
        if math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > 1e-6:
            out.append(p)
    return out


def _lead(m: Mesh, path, d, e, s: float, w: float, t: float) -> None:
    """A lead: a w×t rectangular section along path; d is the "outwards" direction, e runs along the wall."""
    def P(u, z, ss):
        return (d[0] * u + e[0] * ss, d[1] * u + e[1] * ss, z)
    def V(u, z, ss=0.0):
        return (d[0] * u + e[0] * ss, d[1] * u + e[1] * ss, z)
    rings = []
    for u, z, du, dz in path:
        nu, nz = -dz, du  # the normal in the bend plane
        rings.append([
            P(u + nu * t / 2, z + nz * t / 2, s - w / 2), P(u + nu * t / 2, z + nz * t / 2, s + w / 2),
            P(u - nu * t / 2, z - nz * t / 2, s + w / 2), P(u - nu * t / 2, z - nz * t / 2, s - w / 2),
        ])
        rings[-1].append((V(nu, nz), V(-nu, -nz), V(du, dz)))
    for (r0, r1) in zip(rings, rings[1:]):
        n0, n1 = r0[4], r1[4]
        # top (+n), bottom (-n) and the two side faces
        m.quad(r0[0], r1[0], r1[1], r0[1], n0[0], n1[0], n1[0], n0[0])
        m.quad(r0[2], r1[2], r1[3], r0[3], n0[1], n1[1], n1[1], n0[1])
        m.quad(r0[1], r1[1], r1[2], r0[2], e, e, e, e)
        ne = (-e[0], -e[1], -e[2])
        m.quad(r0[3], r1[3], r1[0], r0[0], ne, ne, ne, ne)
    for r, sign in ((rings[0], -1), (rings[-1], 1)):
        tt = r[4][2]
        m.poly(r[:4] if sign > 0 else r[3::-1], (tt[0] * sign, tt[1] * sign, tt[2] * sign))


def plcc(pins: int) -> dict[tuple[float, float, float], Mesh]:
    k = pins // 4
    b = ((k - 1) * PITCH + 3.9) / 2          # half-side of the body: 5.76 mm for 28, 8.3 mm for 44
    z0, zl, z2, z3 = 0.75, 2.55, 3.3, 3.95    # bottom, where the leads exit, start of the bevel, top
    t, w = 0.25, 0.5
    body, dimple, metal = Mesh(), Mesh(), Mesh()
    _body(body, b, z0, 1.6, z2, z3)
    _disk(dimple, 0.0, b - 0.4 - 1.1, z3 + 0.003, 0.5)        # the mark near pin 1 (centre of the top row)
    path = _lead_path(b, zl, t)
    for d, e in (((1, 0, 0), (0, 1, 0)), ((0, 1, 0), (-1, 0, 0)), ((-1, 0, 0), (0, -1, 0)), ((0, -1, 0), (1, 0, 0))):
        for i in range(k):
            _lead(metal, path, d, e, (i - (k - 1) / 2) * PITCH, w, t)
    return {BODY: body, DIMPLE: dimple, METAL: metal}


def write_glb(parts: dict[tuple[float, float, float], Mesh], dest: Path) -> None:
    buf = bytearray()
    views, accessors, materials, prims = [], [], [], []

    def add(data: bytes, target: int) -> int:
        while len(buf) % 4:
            buf.append(0)
        views.append({"buffer": 0, "byteOffset": len(buf), "byteLength": len(data), "target": target})
        buf.extend(data)
        return len(views) - 1

    for color, m in parts.items():
        if not m.idx:
            continue
        pv = add(b"".join(struct.pack("<3f", *p) for p in m.pos), 34962)
        nv = add(b"".join(struct.pack("<3f", *_unit(n)) for n in m.nrm), 34962)
        iv = add(struct.pack(f"<{len(m.idx)}I", *m.idx), 34963)
        lo = [min(p[i] for p in m.pos) for i in range(3)]
        hi = [max(p[i] for p in m.pos) for i in range(3)]
        accessors += [
            {"bufferView": pv, "componentType": 5126, "count": len(m.pos), "type": "VEC3", "min": lo, "max": hi},
            {"bufferView": nv, "componentType": 5126, "count": len(m.nrm), "type": "VEC3"},
            {"bufferView": iv, "componentType": 5125, "count": len(m.idx), "type": "SCALAR"},
        ]
        materials.append({"pbrMetallicRoughness": {"baseColorFactor": [*color, 1.0], "metallicFactor": 0.0,
                                                   "roughnessFactor": 0.5}, "doubleSided": True})
        a = len(accessors)
        prims.append({"attributes": {"POSITION": a - 3, "NORMAL": a - 2}, "indices": a - 1,
                      "material": len(materials) - 1})
    while len(buf) % 4:
        buf.append(0)
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
           "meshes": [{"primitives": prims}], "materials": materials, "accessors": accessors,
           "bufferViews": views, "buffers": [{"byteLength": len(buf)}]}
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    out = struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(buf))
    out += struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(buf), 0x004E4942) + bytes(buf)
    dest.write_bytes(out)


def build(name: str, dest: Path) -> None:
    write_glb(plcc(CUSTOM[name]), dest)
