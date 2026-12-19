"""Collects the needed Phosphor icons (MIT) into one local sprite, app/static/icons.svg.

The site runs on a local network without internet access, so icons are not loaded from a CDN.
Usage:
    npm pack @phosphor-icons/core && tar xzf phosphor-icons-core-*.tgz
    python tools/build_icons.py package/assets/regular
In templates: {{ ui.icon("plus") }}. To add an icon, add it to ICONS and run this again.
"""
import re
import sys
from pathlib import Path

# our name -> the Phosphor name (regular weight)
ICONS = {
    "plus": "plus", "minus": "minus", "edit": "pencil-simple", "copy": "copy", "trash": "trash", "x": "x",
    "check": "check", "camera": "camera", "image": "image", "file": "file-text", "pdf": "file-pdf",
    "link": "link", "upload": "upload-simple", "download": "download-simple", "box": "package",
    "drawer": "tray", "place": "warehouse", "history": "clock-counter-clockwise", "journal": "arrows-down-up",
    "tag": "tag", "gear": "gear-six", "sliders": "sliders-horizontal", "filter": "funnel", "alert": "warning",
    "warning-circle": "warning-circle", "info": "info", "question": "question", "chip": "cpu",
    "circuitry": "circuitry", "shield": "shield-check", "database": "database", "search": "magnifying-glass",
    "menu": "list", "moon": "moon", "sun": "sun", "catalog": "squares-four", "tree": "tree-structure",
    "code": "code", "sign-in": "sign-in", "sign-out": "sign-out", "stack": "stack", "coins": "coins",
    "caret-down": "caret-down", "arrow-right": "arrow-right", "house": "house-simple",
    "check-circle": "check-circle", "arrow-up-right": "arrow-up-right", "arrow-left": "arrow-left", "map-pin": "map-pin",
    "language": "translate",
}


# our own: schematic symbols of the component categories, drawn with lines (not Phosphor)
CUSTOM = {
    "cat-resistors": '<path d="M16 128H64M192 128H240"/><rect x="64" y="96" width="128" height="64" rx="10"/>',
    "cat-potentiometers": '<path d="M16 128H64M192 128H240"/><rect x="64" y="96" width="128" height="64" rx="10"/><path d="M80 200L184 56M148 56H184V92"/>',
    "cat-capacitors": '<path d="M16 128H104M152 128H240M104 56V200M152 56V200"/>',
    "cat-inductors": '<path d="M16 136H48A20 20 0 0 1 88 136A20 20 0 0 1 128 136A20 20 0 0 1 168 136A20 20 0 0 1 208 136H240"/>',
    "cat-diodes": '<path d="M16 128H88M168 128H240M168 68V188"/><path d="M88 68V188L168 128Z"/>',
    "cat-leds": '<path d="M16 152H64M144 152H176M144 96V208"/><path d="M64 96V208L144 152Z"/><path d="M164 76L204 36M180 36H204V60M196 100L236 60M212 60H236V84"/>',
    "cat-transistors": '<circle cx="136" cy="128" r="96"/><path d="M24 128H104M104 80V176M104 108L168 68V16M104 148L168 188V240"/><path d="M134 184L168 188L156 156"/>',
    "cat-ics": '<rect x="72" y="40" width="112" height="176" rx="12"/><path d="M40 72H72M40 112H72M40 152H72M40 192H72M184 72H216M184 112H216M184 152H216M184 192H216"/><path d="M116 40A12 12 0 0 0 140 40"/>',
    "cat-mcu": '<rect x="56" y="56" width="144" height="144" rx="14"/><rect x="100" y="100" width="56" height="56" rx="6"/><path d="M96 24V56M128 24V56M160 24V56M96 200V232M128 200V232M160 200V232M24 96H56M24 128H56M24 160H56M200 96H232M200 128H232M200 160H232"/>',
    "cat-power": '<path d="M16 128H100M156 128H240M100 48V208M156 88V168M196 48V80M180 64H212"/>',
    "cat-crystals": '<path d="M16 128H64M192 128H240M64 72V184M192 72V184"/><rect x="96" y="56" width="64" height="144" rx="8"/>',
    "cat-connectors": '<path d="M96 24V72M160 24V72"/><path d="M64 72H192V136A64 64 0 0 1 64 136Z"/><path d="M128 200V240"/>',
    "cat-switches": '<path d="M16 168H64M192 168H240M74 162L178 98"/><circle cx="64" cy="168" r="10"/><circle cx="192" cy="168" r="10"/>',
    "cat-relays": '<rect x="24" y="80" width="88" height="96" rx="10"/><path d="M24 176L112 80M112 128H136M152 192H176L224 136M224 192H240M136 128V64H200"/>',
    "cat-fuses": '<rect x="56" y="88" width="144" height="80" rx="12"/><path d="M16 128H240"/>',
    "cat-sensors": '<path d="M40 184A96 96 0 1 1 216 184"/><path d="M128 168L176 104"/><circle cx="128" cy="168" r="14"/>',
    "cat-modules": '<rect x="24" y="48" width="208" height="160" rx="16"/><rect x="96" y="96" width="64" height="64" rx="6"/><path d="M56 80H72M56 176H72M184 80H200M184 176H200"/>',
    "cat-displays": '<rect x="24" y="40" width="208" height="144" rx="14"/><path d="M96 224H160M128 184V224M100 80H156M100 144H156M96 84V140M160 84V140"/>',
}
CUSTOM_ATTRS = 'fill="none" stroke="currentColor" stroke-width="18" stroke-linecap="round" stroke-linejoin="round"'


def main(src: str) -> None:
    src_dir = Path(src)
    out = ['<svg xmlns="http://www.w3.org/2000/svg" style="display:none">',
           "<!-- Phosphor Icons (regular), MIT License, https://phosphoricons.com -->"]
    for ours, theirs in ICONS.items():
        svg = (src_dir / f"{theirs}.svg").read_text()
        inner = re.search(r"<svg[^>]*>(.*)</svg>", svg, re.S).group(1).strip()
        out.append(f'<symbol id="{ours}" viewBox="0 0 256 256">{inner}</symbol>')
    out.append("<!-- category symbols: EPManager's own -->")
    for name, inner in CUSTOM.items():
        out.append(f'<symbol id="{name}" viewBox="0 0 256 256"><g {CUSTOM_ATTRS}>{inner}</g></symbol>')
    out.append("</svg>")
    dest = Path(__file__).resolve().parent.parent / "app" / "static" / "icons.svg"
    dest.write_text("\n".join(out) + "\n")
    print(f"{len(ICONS)} icons -> {dest}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "package/assets/regular")
