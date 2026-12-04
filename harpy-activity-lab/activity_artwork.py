"""Catalog artwork and normalized campaign uploads."""

import base64
import binascii
import json
import re
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

ROOT = Path(__file__).resolve().parent / "artwork"
CATALOG = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
ARTWORK = {entry["id"]: entry for entry in CATALOG}
KINDS = {"scene", "pilot", "frame"}
UPLOAD_KINDS = {"pilot", "frame", "handler"}
UPLOAD_ID = re.compile(r"upload-[0-9a-f]{32}")
MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_ENCODED_BYTES = 4 * ((MAX_UPLOAD_BYTES + 2) // 3)
UPLOAD_BODY_LIMIT = MAX_ENCODED_BYTES + 2048
MAX_PIXELS = 24_000_000


class ArtworkUploadError(ValueError):
    """A rejected image that the uploader can replace."""


if len(ARTWORK) != len(CATALOG) or any(
    not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", key)
    or entry["kind"] not in KINDS
    or entry["src"] != f"./artwork/{key}.webp"
    or not (ROOT / f"{key}.webp").is_file()
    for key, entry in ARTWORK.items()
):
    raise ValueError("Invalid Activity artwork catalog.")


def validate_selection(kind, selection):
    if selection is None:
        return
    if not isinstance(selection, str) or ARTWORK.get(selection, {}).get("kind") != kind:
        raise ValueError("Select artwork from the corresponding catalog.")


def frame_subject(character_id, playbook, runtime_id):
    return f"{character_id}:{runtime_id or playbook}"


def handler_subject(persona_id):
    return f"handler:{persona_id}"


def current_handler_subject(state, owner):
    persona = state.handler_persona
    if persona is not None and persona.owner == owner and state.handler == owner:
        return handler_subject(persona.id)
    return None


def artwork_bytes(art_id):
    return (ROOT / f"{art_id}.webp").read_bytes()


def webp(image):
    output = BytesIO()
    image.save(output, format="WEBP", quality=86)
    return output.getvalue()


def normalize_upload(kind, encoded, crop):
    if kind == "frame":
        if crop is not None:
            raise ArtworkUploadError("Frame artwork uses the full image.")
    elif kind not in UPLOAD_KINDS or not (
        isinstance(crop, list)
        and len(crop) == 2
        and all(type(value) is int and 0 <= value <= 100 for value in crop)
    ):
        raise ArtworkUploadError("Use the current portrait crop controls.")
    if not isinstance(encoded, str) or not 0 < len(encoded) <= MAX_ENCODED_BYTES:
        raise ArtworkUploadError("Choose an image up to 8 MB.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ArtworkUploadError("Read the image again before filing.") from error
    if len(data) > MAX_UPLOAD_BYTES:
        raise ArtworkUploadError("Choose an image up to 8 MB.")
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as source:
            if source.width * source.height > MAX_PIXELS:
                raise ArtworkUploadError("Choose an image of 24 megapixels or less.")
            if getattr(source, "is_animated", False):
                raise ArtworkUploadError("Choose a still image.")
            image = ImageOps.exif_transpose(source)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as error:
        raise ArtworkUploadError("Choose a readable JPEG, PNG, or WebP image.") from error
    image = image.convert("RGBA" if image.has_transparency_data else "RGB")
    # Orientation has been applied. Write only pixels to the new WebP files.
    image.info.clear()
    if kind == "frame":
        image.thumbnail((640, 800), Image.Resampling.LANCZOS)
        return webp(image), None
    position = (crop[0] / 100, crop[1] / 100)
    scale = max(1, min(160, image.width // 4, image.height // 5))
    square = min(128, image.width, image.height)
    portrait = ImageOps.fit(
        image, (4 * scale, 5 * scale), Image.Resampling.LANCZOS, centering=position
    )
    thumbnail = ImageOps.fit(image, (square, square), Image.Resampling.LANCZOS, centering=position)
    return webp(portrait), webp(thumbnail)
