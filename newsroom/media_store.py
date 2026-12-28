"""Local-only immutable original media store. No CDN calls or public URLs."""
from datetime import datetime, timezone
import hashlib
import io
import re
import struct
import warnings

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_STORE_BYTES = 1024 * 1024 * 1024
MAX_DIMENSION = 10000
MAX_PIXELS = 40_000_000
DIGEST = re.compile(r"[a-f0-9]{64}\Z")
PREFIX = "tct-media:sha256:"
FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS local_media (
    digest TEXT PRIMARY KEY, filename TEXT NOT NULL, mime TEXT NOT NULL,
    width INTEGER NOT NULL, height INTEGER NOT NULL, size INTEGER NOT NULL,
    created_at TEXT NOT NULL, original BLOB NOT NULL, preview_webp BLOB NOT NULL
);
"""


def initialize(db):
    db.executescript(SCHEMA)


def digest_of_reference(value):
    if isinstance(value, str) and value.startswith(PREFIX):
        digest = value[len(PREFIX):]
        if DIGEST.fullmatch(digest):
            return digest
    return None


def reference_for_digest(digest):
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("Invalid local image identifier")
    return PREFIX + digest


def clean_filename(value):
    base = str(value or "").replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(c for c in base if c.isprintable() and ord(c) >= 32 and ord(c) != 127)
    return base.strip()[:160] or "Uploaded image"


def inspect_image(data):
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_FILE_BYTES:
        raise ValueError("Choose a nonempty image no larger than 16 MB")
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError:
        raise ValueError("Image validation requires Pillow; install newsroom/requirements.txt and retry") from None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=list(FORMATS)) as img:
                kind, (width, height) = img.format, img.size
                if kind not in FORMATS or not 0 < width <= MAX_DIMENSION or not 0 < height <= MAX_DIMENSION or width * height > MAX_PIXELS:
                    raise ValueError("Image dimensions are too large or invalid (40 megapixels maximum)")
                if getattr(img, "n_frames", 1) != 1:
                    raise ValueError("Animated images are not supported; choose a still image")
                img.verify()
            # verify() validates structure. A second pass forces full pixel decoding,
            # so truncated JPEG/WebP/PNG files are not accepted as originals.
            with Image.open(io.BytesIO(data), formats=list(FORMATS)) as img:
                img.load()
                oriented=ImageOps.exif_transpose(img)
                thumbnail=oriented.convert("RGBA" if "A" in oriented.getbands() or "transparency" in oriented.info else "RGB")
                thumbnail.thumbnail((640,480),Image.Resampling.LANCZOS)
                thumbnail.info.clear()
                preview=io.BytesIO()
                thumbnail.save(preview,format="WEBP",quality=82)
        return FORMATS[kind], width, height, preview.getvalue()
    except (UnidentifiedImageError, OSError, SyntaxError, EOFError, struct.error, OverflowError,
            Image.DecompressionBombWarning, Image.DecompressionBombError) as err:
        raise ValueError("Choose a valid still JPEG, PNG or WebP image within the size and dimension limits") from err


def metadata(row):
    item = dict(row)
    item.pop("original", None)
    item.pop("preview_webp", None)
    item["reference"] = reference_for_digest(item["digest"])
    item["preview"] = "/media/asset/" + item["digest"]
    return item


def upload(db, data, filename):
    """Return an asset identity. Store the original once, atomically and locally."""
    mime, width, height, preview = inspect_image(data)
    digest = hashlib.sha256(data).hexdigest()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT digest,filename,mime,width,height,size,created_at FROM local_media WHERE digest=?",(digest,)).fetchone()
        if row:
            return metadata(row)
        used = db.execute("SELECT COALESCE(SUM(size),0) FROM local_media").fetchone()[0]
        if used + len(data) > MAX_STORE_BYTES:
            raise ValueError("The local original media library reached its 1 GB safety limit")
        db.execute("INSERT INTO local_media VALUES (?,?,?,?,?,?,?,?,?)",
                   (digest,clean_filename(filename),mime,width,height,len(data),
                    datetime.now(timezone.utc).isoformat(),data,preview))
        row=db.execute("SELECT digest,filename,mime,width,height,size,created_at FROM local_media WHERE digest=?",(digest,)).fetchone()
        return metadata(row)


def listing(db, query="", limit=100):
    return [metadata(row) for row in db.execute("""SELECT digest,filename,mime,width,height,size,created_at
        FROM local_media WHERE instr(lower(filename),lower(?))>0
        ORDER BY created_at DESC,digest LIMIT ?""",(str(query)[:200],max(1,min(100,int(limit)))))]


def asset(db, digest):
    if not isinstance(digest,str) or not DIGEST.fullmatch(digest):
        return None
    return db.execute("SELECT * FROM local_media WHERE digest=?",(digest,)).fetchone()


def thumbnail(db,digest):
    if not isinstance(digest,str) or not DIGEST.fullmatch(digest):
        return None
    row=db.execute("SELECT preview_webp FROM local_media WHERE digest=?",(digest,)).fetchone()
    return row["preview_webp"] if row else None


def require_references(db, references):
    for value in references:
        if isinstance(value,str) and value.startswith("tct-media:"):
            digest=digest_of_reference(value)
            if not digest or db.execute("SELECT 1 FROM local_media WHERE digest=?",(digest,)).fetchone() is None:
                raise ValueError("A selected local image is missing or invalid; upload it again before saving")


def verified_asset(db, value):
    digest=digest_of_reference(value)
    row=asset(db,digest)
    if not row or row["mime"] not in FORMATS.values():
        return None
    if len(row["original"])!=row["size"] or hashlib.sha256(row["original"]).hexdigest()!=digest:
        return None
    return row
