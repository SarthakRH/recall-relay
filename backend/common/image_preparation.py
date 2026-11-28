"""Prepare a bounded JPEG or PNG derivative for private evidence storage.

This pure byte-to-byte step does not authorize an upload or retain the original.
The caller must still run it in a resource-limited worker before storage.
"""

import io
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

from common.storage import MAX_OBJECT_BYTES

MAX_IMAGE_PIXELS = 20_000_000
_OUTPUT_FORMATS = {"JPEG", "PNG"}


class InvalidEvidenceImage(ValueError):
    """The supplied bytes cannot become a safe evidence image."""


def prepare_evidence_image(data: bytes) -> bytes:
    """Decode, orient, and re-encode a JPEG/PNG without source metadata.

    Input, decoded pixel count, and output are bounded. The returned bytes can be
    passed directly to ``ObjectStorage.write``; this function never stores them.
    """
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_OBJECT_BYTES:
        raise InvalidEvidenceImage("Image must be nonempty bytes within the 5 MiB limit.")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as source:
                image_format = source.format
                if image_format not in _OUTPUT_FORMATS:
                    raise InvalidEvidenceImage("Only JPEG and PNG images are accepted.")
                if source.width * source.height > MAX_IMAGE_PIXELS:
                    raise InvalidEvidenceImage("Image dimensions exceed the pixel limit.")
                if getattr(source, "n_frames", 1) != 1:
                    raise InvalidEvidenceImage("Multi-frame images are not accepted.")

                source.load()  # Force a complete decode before accepting the image.
                oriented = ImageOps.exif_transpose(source)
                has_alpha = "A" in oriented.getbands() or "transparency" in oriented.info
                mode = "RGBA" if image_format == "PNG" and has_alpha else "RGB"
                pixels = oriented.convert(mode)

                # A fresh canvas keeps pixel data but drops EXIF, ICC, text chunks and
                # any other source-side metadata carried by Pillow's image object.
                clean = Image.new(mode, pixels.size)
                clean.paste(pixels)
                output = io.BytesIO()
                if image_format == "JPEG":
                    clean.save(output, format="JPEG", quality=85, optimize=True)
                else:
                    clean.save(output, format="PNG", optimize=True)
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombWarning,
        Image.DecompressionBombError,
    ) as exc:
        if isinstance(exc, InvalidEvidenceImage):
            raise
        raise InvalidEvidenceImage("Image is malformed or unsafe to decode.") from exc

    prepared = output.getvalue()
    if len(prepared) > MAX_OBJECT_BYTES:
        raise InvalidEvidenceImage("Prepared image exceeds the 5 MiB storage limit.")
    return prepared
