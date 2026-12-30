"""Our own 3D models of packages that the KiCad library lacks (PLCC and some transistors).

The model is built by code straight into GLB (millimetres, Z up, as in KiCad), then
render_packages.py renders it the same way as the KiCad models. No third-party libraries.

Dimensions follow JEDEC MS-018 (PLCC, 1.27 mm pitch): an 11.5 mm body for 28 pins, 16.6 mm for 44;
J-leads come out of the sides and bend under the body.
TO-92S: the outline of the KiCad footprint Package_TO_SOT_THT:TO-92S (4 × 1.52 mm, chamfered on the marked side).
"""
import json
import math
import struct
from pathlib import Path

PITCH = 1.27
BODY = (0.02, 0.02, 0.022)      # black plastic
DIMPLE = (0.07, 0.07, 0.075)    # pin 1 mark: a dimple on the top
METAL = (0.8, 0.8, 0.78)        # leads (the renderer turns light, unsaturated colours into metal)
CAN = (0.36, 0.36, 0.36)        # the case of metal transistors
GOLD = (0.83, 0.69, 0.35)       # gold-plated leads and cases
ORANGE = (0.72, 0.23, 0.05)     # the plastic of KT-13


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

    def add(self, other: "Mesh") -> None:
        i = len(self.pos)
        self.pos += other.pos
        self.nrm += other.nrm
        self.idx += [i + k for k in other.idx]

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


# ---------- transistors: the front of a part looks at -y ----------

Parts = dict[tuple[float, float, float], Mesh]


def _face(m: Mesh, pts, normals) -> None:
    """A convex polygon with a normal for every point, turned the right way round."""
    if sum(a * b for a, b in zip(_cross(_sub(pts[1], pts[0]), _sub(pts[2], pts[0])), normals[0])) < 0:
        pts, normals = pts[::-1], normals[::-1]
    i = len(m.pos)
    m.pos += pts
    m.nrm += normals
    for k in range(1, len(pts) - 1):
        m.idx += [i, i + k, i + k + 1]


def _slab(m: Mesh, outline, lo: float, hi: float, axis: str = "z", hole: tuple[float, float, float] | None = None) -> None:
    """A convex counter-clockwise outline pulled from lo to hi along the axis: "z", points (x, y), or
    "y", points (x, z). hole: a round hole (centre, radius) through it."""
    P = (lambda u, v, w: (u, v, w)) if axis == "z" else (lambda u, v, w: (u, w, v))
    for (u0, v0), (u1, v1) in zip(outline, outline[1:] + outline[:1]):
        _face(m, [P(u0, v0, lo), P(u1, v1, lo), P(u1, v1, hi), P(u0, v0, hi)], [_unit(P(v1 - v0, u0 - u1, 0.0))] * 4)
    if not hole:
        for w, n in ((lo, -1.0), (hi, 1.0)):
            _face(m, [P(u, v, w) for u, v in outline], [P(0.0, 0.0, n)] * len(outline))
        return
    cu, cv, r = hole
    angles = sorted({round(math.atan2(v - cv, u - cu) % (2 * math.pi), 9) for u, v in outline}
                    | {round(2 * math.pi * i / 40, 9) for i in range(40)})

    def edge(a: float) -> tuple[float, float]:
        """Where a ray from the centre of the hole meets the outline."""
        c, s, best = math.cos(a), math.sin(a), math.inf
        for (u0, v0), (u1, v1) in zip(outline, outline[1:] + outline[:1]):
            nu, nv = v1 - v0, u0 - u1
            if (d := c * nu + s * nv) > 1e-9:
                best = min(best, ((u0 - cu) * nu + (v0 - cv) * nv) / d)
        return cu + c * best, cv + s * best

    for a0, a1 in zip(angles, angles[1:] + angles[:1]):
        c0, c1 = ((math.cos(a), math.sin(a)) for a in (a0, a1))
        h0, h1 = ((cu + r * c, cv + r * s) for c, s in (c0, c1))
        for w, n in ((lo, -1.0), (hi, 1.0)):
            _face(m, [P(*h0, w), P(*edge(a0), w), P(*edge(a1), w), P(*h1, w)], [P(0.0, 0.0, n)] * 4)
        n0, n1 = P(-c0[0], -c0[1], 0.0), P(-c1[0], -c1[1], 0.0)
        _face(m, [P(*h0, lo), P(*h1, lo), P(*h1, hi), P(*h0, hi)], [n0, n1, n1, n0])


def _lathe(m: Mesh, profile, cx: float = 0.0, cy: float = 0.0, seg: int = 64) -> None:
    """A body of revolution: the profile (r, z) goes from the top of the axis outwards and down."""
    for (r0, z0), (r1, z1) in zip(profile, profile[1:]):
        nr, _, nz = _unit((z0 - z1, 0.0, r1 - r0))
        for i in range(seg):
            (c0, s0), (c1, s1) = ((math.cos(a), math.sin(a)) for a in (2 * math.pi * i / seg, 2 * math.pi * (i + 1) / seg))
            n0, n1 = (nr * c0, nr * s0, nz), (nr * c1, nr * s1, nz)
            pts = [(r0 * c0, r0 * s0, z0, n0), (r1 * c0, r1 * s0, z1, n0), (r1 * c1, r1 * s1, z1, n1), (r0 * c1, r0 * s1, z0, n1)]
            pts = pts[:3 if r0 == 0 else 4] if r1 else [pts[0], pts[1], pts[3]]
            _face(m, [(x + cx, y + cy, z) for x, y, z, _ in pts], [q[3] for q in pts])


def _rod(m: Mesh, x: float, y: float, r: float, top: float, bottom: float) -> None:
    _lathe(m, [(0.0, top), (r, top), (r, bottom), (0.0, bottom)], x, y, 20)


def _box(m: Mesh, x: float, w: float, y0: float, y1: float, z0: float, z1: float) -> None:
    _slab(m, [(x - w / 2, y0), (x + w / 2, y0), (x + w / 2, y1), (x - w / 2, y1)], z0, z1)


def _shell(m: Mesh, r: float, h: float, z: float = 0.0, bevel: float = 0.25) -> None:
    _lathe(m, [(0.0, z + h), (r - bevel, z + h), (r - bevel * 0.3, z + h - bevel * 0.3), (r, z + h - bevel), (r, z), (0.0, z)])


def can(d: float, h: float, flange: float, circle: float, leads: float, pins=(180, 270, 0), color=CAN, wire=0.24) -> Parts:
    """A round metal can: leads on a circle at the angles pins, a flange with the tab of pin 1."""
    body, legs = Mesh(), Mesh()
    _shell(body, d / 2, h)
    _lathe(body, [(0.0, 0.45), (flange / 2, 0.45), (flange / 2, 0.0), (0.0, 0.0)])
    c, s, f, w = -math.sqrt(0.5), -math.sqrt(0.5), flange / 2, 0.45
    _slab(body, [(c * u - s * v, s * u + c * v) for u, v in ((f - 0.3, -w), (f + 0.8, -w), (f + 0.8, w), (f - 0.3, w))], 0.05, 0.4)
    for a in pins:
        _rod(legs, circle / 2 * math.cos(math.radians(a)), circle / 2 * math.sin(math.radians(a)), wire, 0.0, -leads)
    if color == GOLD:
        body.add(legs)
        return {GOLD: body}
    return {color: body, GOLD: legs}


def to36() -> Parts:
    """A big round case on a stud, two thick leads beside the stud."""
    body, legs = Mesh(), Mesh()
    _lathe(body, [(0.0, 9.0), (10.5, 9.0), (12.0, 8.2), (12.5, 7.0), (12.5, 3.0), (15.8, 3.0), (15.8, 0.0), (0.0, 0.0)])
    stud = [(0.0, 0.0), (3.4, 0.0), (3.4, -2.0)]
    for i in range(16):  # the thread
        stud += [(2.5, -2.4 - i), (3.0, -2.9 - i)]
    _lathe(body, stud + [(2.4, -18.6), (0.0, -18.6)])
    for x in (-8.7, 8.7):
        _rod(legs, x, 0.0, 0.8, 0.0, -17.0)
    return {CAN: body, GOLD: legs}


def to66() -> Parts:
    """TO-3 in small: holes 24.3 mm apart, a can of 15.7 mm."""
    body, legs = Mesh(), Mesh()
    right = [(0.0, -8.9), (4.2, -8.1), (14.0, -3.3), (15.2, -2.0), (15.7, 0.0), (15.2, 2.0), (14.0, 3.3), (4.2, 8.1), (0.0, 8.9)]
    _slab(body, right, 0.0, 1.6, hole=(12.15, 0.0, 1.9))
    _slab(body, [(-x, y) for x, y in right[::-1]], 0.0, 1.6, hole=(-12.15, 0.0, 1.9))
    _shell(body, 7.85, 6.4, 1.6, 0.8)
    for y in (-2.54, 2.54):
        _rod(legs, -2.5, y, 0.4, 0.0, -9.5)
    return {METAL: body, GOLD: legs}


def tabbed(w: float, h: float, t: float, tab: tuple[float, float, float], hole: float, pitch: float, lead: tuple[float, float],
           color=BODY, tab_color=METAL, lead_color=METAL, cut: float = 0.0, neck: float = 0.0, round_leads: bool = False,
           lid=None) -> Parts:
    """A box w × h × t with three leads and a tab (width, height above the body, thickness) at the back.
    cut: the corners of the tab; neck: how far the wide part of a lead goes; lid: the colour of a plate on the front."""
    parts: Parts = {c: Mesh() for c in (color, tab_color, lead_color, *([lid] if lid else []))}
    b = 0.0 if round_leads else w * 0.03  # moulded plastic has slanted edges
    _slab(parts[color], [(-w / 2, 0.0), (w / 2, 0.0), (w / 2, h), (-w / 2, h)], b, t, "y")
    if b:
        inner = [(-w / 2 + b, b), (w / 2 - b, b), (w / 2 - b, h - b), (-w / 2 + b, h - b)]
        outer = [(-w / 2, 0.0), (w / 2, 0.0), (w / 2, h), (-w / 2, h)]
        _face(parts[color], [(x, 0.0, z) for x, z in inner], [(0.0, -1.0, 0.0)] * 4)
        for i in range(4):
            q = [(*outer[i], b), (*outer[(i + 1) % 4], b), (*inner[(i + 1) % 4], 0.0), (*inner[i], 0.0)]
            n = _unit([(0.0, -1.0, -1.0), (1.0, -1.0, 0.0), (0.0, -1.0, 1.0), (-1.0, -1.0, 0.0)][i])
            _face(parts[color], [(x, y, z) for x, z, y in q], [n] * 4)
    tw, th, tt = tab
    _slab(parts[tab_color], [(-tw / 2, h), (tw / 2, h), (tw / 2, h + th - cut), (tw / 2 - cut, h + th), (-tw / 2 + cut, h + th),
                             (-tw / 2, h + th - cut)] if cut else
          [(-tw / 2, h), (tw / 2, h), (tw / 2, h + th), (-tw / 2, h + th)], t - tt, t, "y", (0.0, h + th / 2, hole / 2))
    if lid:
        _slab(parts[lid], [(-w * 0.4, h * 0.1), (w * 0.4, h * 0.1), (w * 0.4, h * 0.9), (-w * 0.4, h * 0.9)], -0.25, 0.0, "y")
    length, width = lead
    for x in (-pitch, 0.0, pitch):
        if round_leads:
            _rod(parts[lead_color], x, t / 2, width / 2, 0.0, -length)
        else:
            _box(parts[lead_color], x, width, t * 0.55, t * 0.55 + 0.5, -length, -neck)
            if neck:
                _box(parts[lead_color], x, width * 1.7, t * 0.55, t * 0.55 + 0.5, -neck, 0.0)
    return parts


def to259() -> Parts:
    """A square metal case with ears on both sides."""
    body, legs = Mesh(), Mesh()
    _slab(body, [(-8.7, 0.0), (8.7, 0.0), (8.7, 17.4), (-8.7, 17.4)], 0.0, 6.0, "y")
    ear = [(8.7, 4.7), (12.5, 4.7), (15.0, 6.6), (15.0, 10.8), (12.5, 12.7), (8.7, 12.7)]
    _slab(body, ear, 4.8, 6.0, "y", (11.9, 8.7, 1.8))
    _slab(body, [(-x, z) for x, z in ear[::-1]], 4.8, 6.0, "y", (-11.9, 8.7, 1.8))
    for x in (-5.08, 0.0, 5.08):
        _rod(legs, x, 3.0, 0.75, 0.0, -14.0)
    return {METAL: body, CAN: legs}


def to267() -> Parts:
    """A flat metal case that narrows to the mounting hole."""
    body, legs = Mesh(), Mesh()
    _slab(body, [(-6.8, 0.0), (6.8, 0.0), (6.8, 12.0), (-6.8, 12.0)], 0.0, 4.6, "y")
    _slab(body, [(-6.8, 12.0), (6.8, 12.0), (6.8, 14.5), (4.0, 19.0), (-4.0, 19.0), (-6.8, 14.5)], 3.2, 4.6, "y", (0.0, 15.4, 1.9))
    for x in (-3.81, 0.0, 3.81):
        _rod(legs, x, 2.3, 0.5, 0.0, -13.0)
    return {CAN: body, METAL: legs}


def flat(outline, h: float, pitch: float, lead: tuple[float, float], y: tuple[float, float], neck: tuple[float, float] = (0, 0),
         color=BODY) -> Parts:
    """A small plastic body (the outline seen from above) with three flat leads: lead and neck are (width, length)."""
    body, legs = Mesh(), Mesh()
    _slab(body, outline, 0.0, h)
    for x in (-pitch, 0.0, pitch):
        _box(legs, x, lead[0], *y, -lead[1], -neck[1])
        if neck[1]:  # wider next to the body
            _box(legs, x, neck[0], *y, -neck[1], 0.0)
    return {color: body, METAL: legs}


def _ribbon(m: Mesh, path, side: int, y: float, w: float, t: float) -> None:
    """A bent flat lead: path points (x, z, dx, dz) of its middle line, side: towards -x or +x."""
    def edge(p, k: int):
        x, z, dx, dz = p
        return (x - dz * k * t / 2) * side, z + dx * k * t / 2
    for p, q in zip(path, path[1:]):
        for k in (-1, 1):
            (x0, z0), (x1, z1) = edge(p, k), edge(q, k)
            n0, n1 = (-p[3] * k * side, 0.0, p[2] * k), (-q[3] * k * side, 0.0, q[2] * k)
            _face(m, [(x0, y - w / 2, z0), (x1, y - w / 2, z1), (x1, y + w / 2, z1), (x0, y + w / 2, z0)], [n0, n1, n1, n0])
            corners = [edge(p, -1), edge(q, -1), edge(q, 1), edge(p, 1)]
            _face(m, [(x, y + k * w / 2, z) for x, z in corners], [(0.0, float(k), 0.0)] * 4)
    (x0, z0), (x1, z1) = edge(path[-1], -1), edge(path[-1], 1)
    _face(m, [(x0, y - w / 2, z0), (x0, y + w / 2, z0), (x1, y + w / 2, z1), (x1, y - w / 2, z1)], [(float(side), 0.0, 0.0)] * 4)


def smd(length: float, width: float, height: float, span: float, pitch: float, lead: float, pins: tuple, gull: bool = False) -> Parts:
    """A small SMD part, the leads at -x and +x: pins are their places in pitches on each side. gull: bent
    leads from the middle of the body, otherwise flat ones at the bottom."""
    body, legs = Mesh(), Mesh()
    t = 0.12 if span < 4 else 0.22
    mid = height * 0.52 if gull else t
    rings = [(0.05 if gull else 0.0, 0.1 if gull else 0.0), (mid, 0.0), (height, min(0.12, height * 0.15))]
    loops = [[(x * (width / 2 - k), y * (length / 2 - k), z) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))] for z, k in rings]
    for lo, hi in zip(loops, loops[1:]):
        for i in range(4):
            a, b, c, d = lo[i], lo[(i + 1) % 4], hi[(i + 1) % 4], hi[i]
            _face(body, [a, b, c, d], [_unit(_cross(_sub(b, a), _sub(d, a)))] * 4)
    _face(body, loops[-1], [(0.0, 0.0, 1.0)] * 4)
    _face(body, loops[0], [(0.0, 0.0, -1.0)] * 4)
    r, ux = 0.12 if span < 4 else 0.25, width / 2 + (span - width) * 0.2
    bend = [math.pi / 2 * i / 8 for i in range(9)]
    path = [(width / 2 - 0.05, mid, 1.0, 0.0), *((ux - r + r * math.sin(a), mid - r + r * math.cos(a), math.cos(a), -math.sin(a)) for a in bend),
            *((ux + r - r * math.cos(a), t / 2 + r - r * math.sin(a), math.sin(a), -math.cos(a)) for a in bend), (span / 2, t / 2, 1.0, 0.0)]
    for side, places in zip((-1, 1), pins):
        for p in places:
            if gull:
                _ribbon(legs, path, side, p * pitch, lead, t)
            else:
                _slab(legs, _rect(side * (width / 2 - 0.05), side * span / 2, p * pitch - lead / 2, p * pitch + lead / 2), 0.0, t)
    return {BODY: body, METAL: legs}


def _rect(x0: float, x1: float, y0: float, y1: float) -> list[tuple[float, float]]:
    x0, x1 = min(x0, x1), max(x0, x1)
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _d_shape(w: float, front: float) -> list[tuple[float, float]]:
    """TO-92 from above: a circle cut by the flat front at y = -front."""
    r = w / 2
    a0 = -math.asin(front / r)
    return [(r * math.cos(a), r * math.sin(a)) for a in (a0 + (math.pi - 2 * a0) * i / 48 for i in range(49))]


TO92S = [(-1.25, -0.76), (1.25, -0.76), (2.0, -0.01), (2.0, 0.76), (-2.0, 0.76), (-2.0, -0.01)]
ATV = [(-3.4, -1.25), (3.4, -1.25), (3.4, 0.75), (2.9, 1.25), (-2.9, 1.25), (-3.4, 0.75)]
KT13 = [(-3.6, -1.2), (-3.3, -1.5), (3.3, -1.5), (3.6, -1.2), (3.6, 1.5), (-3.6, 1.5)]

THREE, FIVE, SIX = ((1, -1), (0,)), ((1, 0, -1), (1, -1)), ((1, 0, -1), (1, 0, -1))
EIGHT = ((1.5, 0.5, -0.5, -1.5),) * 2

# picture name → its model. The round cans, TO-218 and TO-226 follow the KiCad footprints, the rest
# has typical sizes: good for a picture, not for a drawing.
CUSTOM = {
    "plcc-28": lambda: plcc(28), "plcc-44": lambda: plcc(44),
    "to-92s": lambda: flat(TO92S, 3.15, PITCH, (0.4, 4.2), (0.0, 0.4), (0.64, 1.0)),
    "to-226": lambda: flat(_d_shape(4.9, 1.6), 8.0, PITCH, (0.42, 7.5), (-0.2, 0.2)),
    "kt-13": lambda: flat(KT13, 6.0, 2.5, (0.95, 6.5), (-0.12, 0.12), color=ORANGE),
    "to-5": lambda: can(8.3, 6.5, 9.2, 5.08, 13.0), "to-8": lambda: can(13.2, 6.6, 15.2, 7.1, 9.5, wire=0.4),
    "to-46": lambda: can(4.7, 1.8, 5.5, 2.54, 7.0, color=GOLD), "to-52": lambda: can(4.7, 3.3, 5.5, 2.54, 7.0, color=GOLD),
    "to-72": lambda: can(4.7, 5.0, 5.5, 2.54, 7.5, pins=(180, 270, 0, 90), color=GOLD),
    "to-36": to36, "to-66": to66,
    "to-202": lambda: tabbed(10.2, 7.4, 4.4, (7.6, 9.6, 0.6), 3.4, 2.54, (11.0, 0.7), cut=1.4, neck=2.0),
    "to-218": lambda: tabbed(15.2, 12.4, 4.7, (15.2, 8.0, 1.5), 4.1, 5.475, (14.0, 1.2), cut=1.8, neck=3.0),
    "to-254": lambda: tabbed(13.7, 13.7, 6.6, (13.7, 6.5, 1.1), 3.7, 3.81, (13.0, 1.0), CAN, CAN, GOLD, round_leads=True),
    "to-257": lambda: tabbed(10.5, 10.5, 4.9, (10.5, 6.0, 1.0), 3.7, 2.54, (13.0, 0.8), CAN, METAL, METAL, round_leads=True),
    "to-258": lambda: tabbed(17.5, 17.5, 6.6, (17.5, 7.0, 1.2), 4.2, 5.08, (14.0, 1.5), GOLD, GOLD, GOLD, round_leads=True, lid=METAL),
    # sizes from the ROHM package table (length, width, height, span, pitch, lead)
    "sot-723": lambda: smd(1.2, 0.8, 0.5, 1.2, 0.4, 0.22, THREE), "sot-416": lambda: smd(1.6, 0.8, 0.7, 1.6, 0.5, 0.22, THREE, True),
    "sot-553": lambda: smd(1.6, 1.2, 0.5, 1.6, 0.5, 0.22, FIVE), "sot-563": lambda: smd(1.6, 1.2, 0.5, 1.6, 0.5, 0.22, SIX),
    "sot-346": lambda: smd(2.9, 1.6, 1.1, 2.8, 0.95, 0.4, THREE, True), "sot-457": lambda: smd(2.9, 1.6, 1.1, 2.8, 0.95, 0.3, SIX, True),
    "tumt3": lambda: smd(2.0, 1.7, 0.77, 2.1, 0.65, 0.3, THREE), "tumt5": lambda: smd(2.0, 1.7, 0.77, 2.1, 0.65, 0.3, FIVE),
    "tumt6": lambda: smd(2.0, 1.7, 0.77, 2.1, 0.65, 0.3, SIX), "psop8s": lambda: smd(5.0, 5.0, 1.1, 6.0, 1.27, 0.4, EIGHT),
    "atv": lambda: flat(ATV, 4.4, 2.54, (0.5, 9.0), (-0.22, 0.22), (0.65, 1.9)),
    "to-259": to259, "to-267": to267,
}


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
    write_glb(CUSTOM[name](), dest)
