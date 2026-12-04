"""Validate a donation photo and prepare JPEG bytes for image intake."""

from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError


MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_SIDE = 1600


def prepare_donation_photo(raw: bytes) -> bytes:
    """Return a resized JPEG with orientation applied and metadata removed."""
    if not raw:
        raise ValueError("Choose a photo first.")

    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError("Choose a photo smaller than or equal to 8 MiB.")

    try:
        with Image.open(BytesIO(raw), formats=("JPEG", "PNG")) as source:
            if source.width * source.height > MAX_PIXELS:
                raise ValueError("Choose a photo with at most 16 megapixels.")

            if getattr(source, "n_frames", 1) != 1:
                raise ValueError("Choose a single photo.")

            source.load()
            oriented = ImageOps.exif_transpose(source)
            oriented.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)

            # A fresh canvas drops source metadata and makes transparency white.
            rgba = oriented.convert("RGBA")
            canvas = Image.new("RGB", rgba.size, "white")
            canvas.paste(rgba, mask=rgba.getchannel("A"))

            output = BytesIO()
            canvas.save(output, format="JPEG", quality=85)
            return output.getvalue()

    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError("Choose a readable JPEG or PNG photo.") from error