"""Screenshots are scaled down before they go to the model (review T21.A9)."""
import io
import logging

from PIL import Image, UnidentifiedImageError

from .config import MAX_IMAGE_SIDE

log = logging.getLogger("concierge.images")

# Pillow format name -> MIME type of the bytes it writes.
_SAVE_AS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


def downscale_image(raw: bytes, mime: str, max_side: int = MAX_IMAGE_SIDE) -> tuple[bytes, str]:
    """(bytes, mime) with the longest side at most `max_side`, aspect ratio kept.

    A small image, or one Pillow cannot read, is returned unchanged: the model may still read it, and refusing it
    here would be a worse failure than sending it as it is.
    """
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if max(image.size) <= max_side:
                return raw, mime
            image_format = image.format if image.format in _SAVE_AS else "PNG"
            image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            if image_format == "JPEG" and image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            out = io.BytesIO()
            image.save(out, format=image_format)
            return out.getvalue(), _SAVE_AS[image_format]
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        log.warning("Screenshot could not be read for downscaling; sent unchanged.")
        return raw, mime
