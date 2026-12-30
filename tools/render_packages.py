"""Renders package pictures from KiCad library 3D models into app/static/packages/<folder>/ (see folder()).

Models: https://gitlab.com/kicad/libraries/kicad-packages3D (CC-BY-SA 4.0), see package_models.py;
the ones that are not there (PLCC, some transistors) are built by code, see package_custom.py.
How: STEP → GLB (cascadio, OpenCASCADE) → three.js in headless Chrome → a 256×256 PNG with a transparent background.
The site works without internet, so the pictures are kept in the repository; run this only to add
or redraw a package.

Needs (in a separate venv, not the project's): pip install cascadio numpy websockets pillow
three.js:  npm pack three && tar xzf three-*.tgz      (the package/ folder)
Run:
    <venv>/bin/python tools/render_packages.py --three path/to/package --work /tmp/pkg [--only to-92 sot-23]
"""
import argparse
import asyncio
import base64
import functools
import http.server
import io
import json
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import cascadio
import websockets
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from package_custom import CUSTOM, build  # noqa: E402
from package_models import MODELS, folder  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "packages"
RAW = "https://gitlab.com/api/v4/projects/kicad%2Flibraries%2Fkicad-packages3D/repository/files/{}/raw?ref=master"
# an archived mirror on GitHub, for when GitLab rate-limits (429); newer models may be missing there
MIRROR = "https://raw.githubusercontent.com/KiCad/kicad-packages3D/master/{}"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT_HTTP, PORT_CDP, SIZE = 8765, 9334, 256


def download(work: Path, names: list[str]) -> None:
    (work / "step").mkdir(parents=True, exist_ok=True)
    for name in names:
        dest = work / "step" / f"{name}.step"
        if dest.exists():
            continue
        lib, model = MODELS[name].split("/", 1)
        path = f"{lib}.3dshapes/{model}.step"
        url = RAW.format(urllib.parse.quote(path, safe=""))
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                dest.write_bytes(r.read())
            print("downloaded", name)
            continue
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
        try:
            with urllib.request.urlopen(MIRROR.format(urllib.parse.quote(path)), timeout=120) as r:
                dest.write_bytes(r.read())
            print("downloaded (mirror)", name)
            continue
        except urllib.error.HTTPError:
            pass
        for attempt in range(8):  # GitLab rate-limits (429): wait and try again
            try:
                with urllib.request.urlopen(url, timeout=120) as r:
                    dest.write_bytes(r.read())
                break
            except urllib.error.HTTPError as e:
                if e.code != 429 or attempt == 7:
                    raise
                wait = int(e.headers.get("Retry-After") or 0) or 10 * (attempt + 1)
                if wait > 120:  # too long: skip it, the next run will fetch it
                    print(f"SKIPPED {name}: GitLab asks to wait {wait} s")
                    dest.unlink(missing_ok=True)
                    break
                print(f"429, waiting {wait} s")
                time.sleep(wait)
        if dest.exists():
            print("downloaded", name)


def convert(work: Path, names: list[str]) -> None:
    (work / "web" / "glb").mkdir(parents=True, exist_ok=True)
    for name in names:
        if name in CUSTOM:
            build(name, work / "web" / "glb" / f"{name}.glb")
            continue
        cascadio.step_to_glb(str(work / "step" / f"{name}.step"), str(work / "web" / "glb" / f"{name}.glb"),
                             tol_linear=0.005, tol_angular=0.3, tol_relative=False)


def serve(web: Path) -> None:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(web))
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT_HTTP), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def save_png(data_url: str, dest: Path) -> None:
    """Crop to the content, centre it in a square with a small margin, scale down to SIZE."""
    img = Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))).convert("RGBA")
    img = img.crop(img.getchannel("A").getbbox())
    side = int(max(img.size) * 1.08)
    square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    square.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    square.resize((SIZE, SIZE), Image.LANCZOS).save(dest, optimize=True)


async def render(names: list[str]) -> None:
    for _ in range(100):
        try:
            tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT_CDP}/json"))
            break
        except OSError:
            time.sleep(0.2)
    ws_url = next(t["webSocketDebuggerUrl"] for t in tabs if t["type"] == "page")
    async with websockets.connect(ws_url, max_size=200_000_000) as ws:
        seq = 0

        async def call(method, **params):
            nonlocal seq
            seq += 1
            my = seq
            await ws.send(json.dumps({"id": my, "method": method, "params": params}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("id") == my:
                    return msg.get("result", msg)

        async def js(expr, wait=False):
            r = await call("Runtime.evaluate", expression=expr, awaitPromise=wait, returnByValue=True)
            return r.get("result", {}).get("value")

        await call("Page.navigate", url=f"http://127.0.0.1:{PORT_HTTP}/render.html")
        for _ in range(200):
            if await js("window.ready === true"):
                break
            await asyncio.sleep(0.1)
        OUT.mkdir(parents=True, exist_ok=True)
        for name in names:
            url = await js(f"renderModel('glb/{name}.glb')", wait=True)
            if not url:
                print("FAILED", name)
                continue
            dest = OUT / folder(name) / f"{name}.png"
            dest.parent.mkdir(parents=True, exist_ok=True)
            for stale in OUT.rglob(f"{name}.png"):  # in case the picture moved to another folder
                if stale != dest:
                    stale.unlink()
            save_png(url, dest)
            print("rendered", name)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--three", required=True, help="the package/ folder of the three npm package")
    ap.add_argument("--work", required=True, help="a folder for models and intermediate files")
    ap.add_argument("--only", nargs="*", help="only these pictures")
    args = ap.parse_args()
    names = args.only or [*MODELS, *CUSTOM]
    work = Path(args.work)
    download(work, [n for n in names if n not in CUSTOM])
    names = [n for n in names if n in CUSTOM or (work / "step" / f"{n}.step").exists()]
    convert(work, names)
    web = work / "web"
    shutil.copy(Path(__file__).parent / "packages" / "render.html", web / "render.html")
    if not (web / "three").exists():
        (web / "three").symlink_to(Path(args.three).resolve())
    serve(web)
    import subprocess
    chrome = subprocess.Popen([CHROME, "--headless=new", "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
                               f"--user-data-dir={work / 'chrome'}", f"--remote-debugging-port={PORT_CDP}",
                               "--window-size=800,800", "about:blank"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        asyncio.run(render(names))
    finally:
        chrome.terminate()


if __name__ == "__main__":
    main()
