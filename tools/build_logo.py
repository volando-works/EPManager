"""The EPManager logo: the Volando "V" monogram (two faceted wings, differently shaded, an orange point at the
vertex) made into an LED: the wings are its body, two leads rise from their tops like a component's legs, and
the orange point is the light at the tip.

    .venv/bin/python tools/build_logo.py

writes app/static/logo.svg (the site), favicon-64.png (the tab icon fallback) and logo.png (1024 px, for other uses).
The PNGs are drawn with Pillow from the same geometry (4× supersampled), so no SVG renderer is needed."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "app" / "static"
S = 256                         # the design grid
BG, INK, ORANGE = "#0c0c0d", "#f2f1ed", "#eaa23a"
GREY, DARK, LEAD = "#8f8f8a", "#5a5a57", "#cfcfca"

TOP, TIP, INNER = 84, 200, 168       # y of the wings' tops, of the vertex, of where the inner edges meet
L_OUT, L_IN, R_IN, R_OUT = 58, 98, 158, 198
left = [(L_OUT, TOP), (L_IN, TOP), (128, INNER), (128, TIP)]                     # the lit wing
right = [(R_IN, TOP), (R_OUT, TOP), (128, TIP), (128, INNER)]                    # the shaded wing
facet = [(R_IN, TOP), (128, INNER), (128 + (R_IN - 128) * .45, TOP + (INNER - TOP) * .55)]  # its darker inner face
legs = [((L_OUT + L_IN) / 2, 40), ((R_IN + R_OUT) / 2, 40)]                      # tops of the two leads
LEG_W = 8
led, led_r = (128, TIP + 10), 8


def svg() -> str:
    pt = lambda p: f"{p[0]:.2f},{p[1]:.2f}"  # noqa: E731
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {S} {S}" role="img" aria-label="EPManager">',
             f'<rect width="{S}" height="{S}" rx="56" fill="{BG}"/>',
             *[f'<line x1="{x:.2f}" y1="{y}" x2="{x:.2f}" y2="{TOP + 2}" stroke="{LEAD}" stroke-width="{LEG_W}" '
               'stroke-linecap="round"/>' for x, y in legs],
             f'<polygon points="{" ".join(pt(p) for p in left)}" fill="{INK}"/>',
             f'<polygon points="{" ".join(pt(p) for p in right)}" fill="{GREY}"/>',
             f'<polygon points="{" ".join(pt(p) for p in facet)}" fill="{DARK}"/>',
             f'<circle cx="{led[0]}" cy="{led[1]}" r="{led_r * 2.3:.2f}" fill="{ORANGE}" opacity=".18"/>',
             f'<circle cx="{led[0]}" cy="{led[1]}" r="{led_r}" fill="{ORANGE}"/>',
             "</svg>"]
    return "\n".join(parts) + "\n"


def png(size: int, radius: float = 56) -> Image.Image:
    f = size * 4 / S  # supersampled, then scaled down for smooth edges
    sc = lambda p: (p[0] * f, p[1] * f)  # noqa: E731
    circle = lambda d, c, r, fill: d.ellipse((c[0] * f - r * f, c[1] * f - r * f, c[0] * f + r * f, c[1] * f + r * f), fill=fill)  # noqa: E731
    img = Image.new("RGBA", (size * 4, size * 4), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size * 4 - 1, size * 4 - 1), radius=radius * f, fill=BG)
    for x, y in legs:
        d.line([sc((x, y)), sc((x, TOP + 2))], fill=LEAD, width=round(LEG_W * f))
        circle(d, (x, y), LEG_W / 2, LEAD)
    d.polygon([sc(p) for p in left], fill=INK)
    d.polygon([sc(p) for p in right], fill=GREY)
    d.polygon([sc(p) for p in facet], fill=DARK)
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    circle(ImageDraw.Draw(glow), led, led_r * 2.3, ORANGE + "2e")
    img = Image.alpha_composite(img, glow)
    circle(ImageDraw.Draw(img), led, led_r, ORANGE)
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    (OUT / "logo.svg").write_text(svg(), encoding="utf-8")
    png(64).save(OUT / "favicon-64.png", optimize=True)
    png(1024).save(OUT / "logo.png", optimize=True)
    print("written:", ", ".join(p.name for p in (OUT / "logo.svg", OUT / "favicon-64.png", OUT / "logo.png")))
