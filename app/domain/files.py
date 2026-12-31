"""Photos of parts and storage locations, and attached files (datasheets)."""
import hashlib
import http.client
import io
import ipaddress
import re
import socket
import secrets
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image, ImageOps
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import MAX_UPLOAD_MB, MEDIA_DIR
from ..i18n import _
from ..models import Attachment, Location, Part
from .errors import ValidationError


MAX_MPX = 50  # megapixels of a PNG, WEBP or GIF: a tiny file can unpack into gigabytes of memory


def _check_size(data: bytes):
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise ValidationError(_("The file is larger than {mb} MB", mb=MAX_UPLOAD_MB))


def _store_photo(data: bytes, name: str) -> str:
    """Saves an image as photos/<name>.jpg (up to 1600 px) with a thumbnail; returns its path in media."""
    _check_size(data)
    try:
        img = Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP", "GIF", "BMP"))  # not the 40 rare ones
        img.draft("RGB", (1600, 1600))  # a JPEG is decoded at a reduced size right away: a large photo needs little memory
        if img.width * img.height > MAX_MPX * 1_000_000:
            raise ValidationError(_("The picture is too large: at most {n} megapixels", n=MAX_MPX))
        img = ImageOps.exif_transpose(img)
        if img.has_transparency_data:  # on white: without it the transparent parts would turn black
            img = img.convert("RGBA")
            img = Image.alpha_composite(Image.new("RGBA", img.size, "white"), img)
        img = img.convert("RGB")  # this is where Pillow really decodes the file, so broken images fail here
    except ValidationError:
        raise
    except Exception:
        raise ValidationError(_("This does not look like an image, or the file is damaged (JPG, PNG, WEBP, GIF are supported)"))
    big = img.copy()
    big.thumbnail((1600, 1600))
    big.save(MEDIA_DIR / "photos" / f"{name}.jpg", "JPEG", quality=85)
    img.thumbnail((320, 320))
    img.save(MEDIA_DIR / "photos" / f"{name}_t.jpg", "JPEG", quality=80)
    return f"photos/{name}.jpg"


def store_photo(owner: Part | Location, data: bytes) -> str:
    """Only the files (this takes seconds for a large photo); set_photo() then makes them the owner's photo."""
    return _store_photo(data, f"{'loc' if isinstance(owner, Location) else ''}{owner.id}-{secrets.token_hex(4)}")


def set_photo(db: Session, owner: Part | Location, path: str) -> None:
    old = owner.photo
    owner.photo = path
    db.commit()
    if old:
        _remove_photo(old)


def save_photo(db: Session, part: Part, data: bytes) -> Part:
    set_photo(db, part, store_photo(part, data))
    return part


def save_location_photo(db: Session, loc: Location, data: bytes) -> Location:
    set_photo(db, loc, store_photo(loc, data))
    return loc


def remove_location_photo(db: Session, loc: Location) -> None:
    if loc.photo:
        _remove_photo(loc.photo)
        loc.photo = ""
        db.commit()


def remove_photo(db: Session, part: Part) -> None:
    if part.photo:
        _remove_photo(part.photo)
        part.photo = ""
        db.commit()


def thumb(photo: str) -> str:
    return photo[:-4] + "_t.jpg" if photo else ""


def remove_photo_files(photo: str) -> None:
    """A photo and its thumbnail, e.g. of a location that was deleted."""
    if photo:
        _remove_photo(photo)


def _remove_photo(photo: str):
    for p in (photo, thumb(photo)):
        (MEDIA_DIR / p).unlink(missing_ok=True)


SAFE_EXT = re.compile(r"^\.[a-z0-9_]{1,16}$")  # .zip, .step, .kicad_sch…
# a browser would run such files as a page of our site, so they are stored as .bin (download only)
ACTIVE_EXT = {".html", ".htm", ".xhtml", ".shtml", ".svg", ".svgz", ".xml", ".xsl", ".js", ".mjs", ".php"}


def save_attachment(db: Session, part: Part, data: bytes, filename: str, *, title: str = "",
                    kind: str = "datasheet", source_url: str = "") -> Attachment:
    _check_size(data)
    if not data:
        raise ValidationError(_("The file is empty"))
    sha = hashlib.sha256(data).hexdigest()
    ext = Path(filename or "").suffix.lower()
    if not SAFE_EXT.match(ext or "") or ext in ACTIVE_EXT:
        ext = ".pdf" if data[:4] == b"%PDF" else ".bin"
    rel = f"files/{sha[:2]}/{sha}{ext}"
    dest = MEDIA_DIR / rel
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    existing = next((a for a in part.attachments if a.sha256 == sha), None)
    if existing:
        return existing
    att = Attachment(part=part, kind=kind, title=title or Path(filename or "file").stem, path=rel,
                     original_name=filename or "", sha256=sha, size=len(data), source_url=source_url)
    db.add(att)
    db.commit()
    return att


_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _public_ip(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%")[0])
    if ip.version == 6 and (ip.ipv4_mapped or ip in _NAT64):  # an IPv4 address written inside an IPv6 one
        ip = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
    return ip.is_global


def _public_host(url: str) -> bool:
    """Datasheets are on the internet. A link (or a redirect, e.g. from a prompt an AI assistant read) must not make
    the site fetch pages of the home network or of this computer (a router's settings) and keep them as a file."""
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port  # "http://site:99999/" is a broken link, not a server error
    except ValueError:
        return False
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    try:
        addrs = {ai[4][0] for ai in socket.getaddrinfo(u.hostname, port or (443 if u.scheme == "https" else 80))}
    except (OSError, UnicodeError):
        return True  # cannot resolve: the download itself will fail with a clear message
    return all(_public_ip(a) for a in addrs)


class _PublicHTTP(http.client.HTTPConnection):
    """Looks at the address really connected to: a name can lead to the internet when it is checked and to the home
    network a moment later. (With a proxy the connection goes to the proxy, so only the name is checked.)"""
    def connect(self):
        super().connect()
        if not urllib.request.getproxies() and not _public_ip(self.sock.getpeername()[0]):
            self.close()
            raise ValidationError(_("The link leads to an address in a local network: only links on the internet can be downloaded"))


class _PublicHTTPS(http.client.HTTPSConnection, _PublicHTTP):
    """HTTPSConnection.connect() calls the check above before it says anything to the server."""


class _OpenHTTP(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_PublicHTTP, req)


class _OpenHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PublicHTTPS, req)


class _PublicOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _public_host(newurl):
            raise ValidationError(_("The link leads to an address in a local network: only links on the internet can be downloaded"))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_photo(url: str) -> bytes:
    """A photo from a link; whether it is an image at all is checked when it is saved."""
    return download_url(url, image=True)[0]


def download_url(url: str, image: bool = False) -> tuple[bytes, str]:
    """Downloads a file (a datasheet, or a photo: image=True) from a link. Returns (bytes, file name)."""
    url = urllib.parse.quote(url.strip(), safe="%/:=&?~#+!$,;'@()*[]")  # copied with spaces or letters like "ї"
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValidationError(_("An http:// or https:// link is needed"))
    if not _public_host(url):
        raise ValidationError(_("The link leads to an address in a local network: only links on the internet can be downloaded"))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (EPManager file fetch)"})
    limit = MAX_UPLOAD_MB * 1024 * 1024
    opener = urllib.request.build_opener(_PublicOnly, _OpenHTTP, _OpenHTTPS)
    try:
        with opener.open(req, timeout=30) as resp:
            data = resp.read(limit + 1)
            cd = resp.headers.get("Content-Disposition", "")
            ctype = resp.headers.get("Content-Type", "")
    except ValidationError:
        raise
    except Exception as e:
        raise ValidationError(_("Could not download the file: {error}", error=e))
    if len(data) > limit:
        raise ValidationError(_("The file is larger than {mb} MB", mb=MAX_UPLOAD_MB))
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
    name = urllib.parse.unquote(m.group(1)) if m else Path(urllib.parse.unquote(parsed.path)).name
    if image and "text/html" in ctype:
        raise ValidationError(_("The link leads to a web page, not a picture. Open the picture itself and copy its address."))
    if "text/html" in ctype and data[:4] != b"%PDF":
        raise ValidationError(_("The link leads to a web page, not a file. A direct link to a PDF is needed."))
    if not name:
        name = "datasheet.pdf" if data[:4] == b"%PDF" else "file.bin"
    return data, name


def delete_attachment(db: Session, att: Attachment) -> None:
    path, part = att.path, att.part
    db.delete(att)
    db.commit()
    db.expire(part, ["attachments"])  # otherwise the same file uploaded right after would seem to be there already
    _remove_if_orphan(db, path)


def _remove_if_orphan(db: Session, path: str):
    if db.scalar(select(func.count()).select_from(Attachment).where(Attachment.path == path)) == 0:
        (MEDIA_DIR / path).unlink(missing_ok=True)


def cleanup_files(db: Session, attachment_paths: list[str], photo: str) -> None:
    """Removes the files of a deleted part (a datasheet stays if another part uses it)."""
    for path in attachment_paths:
        _remove_if_orphan(db, path)
    if photo:
        _remove_photo(photo)
