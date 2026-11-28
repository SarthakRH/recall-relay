"""Synthetic image inputs only; no upload route, database, or network access."""

import io

import pytest
from PIL import Image, PngImagePlugin

from common import image_preparation as preparation
from common.storage import MAX_OBJECT_BYTES, LocalStorage


def image_bytes(image, image_format, **save_options):
    output = io.BytesIO()
    image.save(output, format=image_format, **save_options)
    return output.getvalue()


@pytest.mark.parametrize("image_format", ["JPEG", "PNG"])
def test_accepted_image_is_reencoded_and_suitable_for_private_storage(image_format, tmp_path):
    source = Image.new("RGB", (3, 2), "#317a9c")
    original = image_bytes(source, image_format)

    prepared = preparation.prepare_evidence_image(original)

    assert prepared != original
    with Image.open(io.BytesIO(prepared)) as decoded:
        decoded.load()
        assert decoded.format == image_format
        assert decoded.size == (3, 2)
    adapter = LocalStorage(tmp_path / "private")
    reference = adapter.write(prepared)
    assert adapter.read(reference) == prepared


def test_jpeg_exif_orientation_is_applied_and_metadata_is_removed():
    exif = Image.Exif()
    exif[274] = 6  # Rotate 90 degrees clockwise for display.
    exif[270] = "synthetic-private-description"
    original = image_bytes(Image.new("RGB", (2, 3), "red"), "JPEG", exif=exif)

    prepared = preparation.prepare_evidence_image(original)

    assert b"synthetic-private-description" not in prepared
    with Image.open(io.BytesIO(prepared)) as decoded:
        assert decoded.size == (3, 2)
        assert not decoded.getexif()
        assert "icc_profile" not in decoded.info


def test_png_text_and_icc_metadata_are_removed_but_transparency_is_kept():
    text = PngImagePlugin.PngInfo()
    text.add_text("Comment", "synthetic-private-note")
    original = image_bytes(
        Image.new("RGBA", (2, 2), (12, 34, 56, 0)),
        "PNG",
        pnginfo=text,
        icc_profile=b"synthetic-icc-profile",
    )

    prepared = preparation.prepare_evidence_image(original)

    assert b"synthetic-private-note" not in prepared
    assert b"synthetic-icc-profile" not in prepared
    with Image.open(io.BytesIO(prepared)) as decoded:
        assert decoded.format == "PNG"
        assert decoded.mode == "RGBA"
        assert decoded.getpixel((0, 0))[3] == 0
        assert "Comment" not in decoded.info
        assert "icc_profile" not in decoded.info


@pytest.mark.parametrize("invalid", [b"", b"not an image", b"<svg></svg>", None, "text"])
def test_non_images_and_non_bytes_are_rejected(invalid):
    with pytest.raises(preparation.InvalidEvidenceImage):
        preparation.prepare_evidence_image(invalid)


def test_unsupported_format_and_truncated_jpeg_are_rejected():
    gif = image_bytes(Image.new("RGB", (2, 2)), "GIF")
    jpeg = image_bytes(Image.new("RGB", (16, 16)), "JPEG")

    for invalid in (gif, jpeg[:-8]):
        with pytest.raises(preparation.InvalidEvidenceImage):
            preparation.prepare_evidence_image(invalid)


def test_input_byte_limit_is_checked_before_decode():
    with pytest.raises(preparation.InvalidEvidenceImage, match="5 MiB"):
        preparation.prepare_evidence_image(b"x" * (MAX_OBJECT_BYTES + 1))


def test_decoded_pixel_limit_is_checked_before_loading(monkeypatch):
    monkeypatch.setattr(preparation, "MAX_IMAGE_PIXELS", 3)
    small_file = image_bytes(Image.new("RGB", (2, 2)), "PNG")

    with pytest.raises(preparation.InvalidEvidenceImage, match="pixel limit"):
        preparation.prepare_evidence_image(small_file)


def test_decoder_decompression_bomb_is_rejected(monkeypatch):
    small_file = image_bytes(Image.new("RGB", (2, 2)), "PNG")
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1)

    with pytest.raises(preparation.InvalidEvidenceImage, match="unsafe to decode"):
        preparation.prepare_evidence_image(small_file)


def test_prepared_byte_limit_is_checked_before_storage(monkeypatch):
    original = image_bytes(Image.new("RGB", (2, 2)), "PNG")

    def oversized_save(self, output, **kwargs):
        output.write(b"x" * (MAX_OBJECT_BYTES + 1))

    monkeypatch.setattr(Image.Image, "save", oversized_save)
    with pytest.raises(preparation.InvalidEvidenceImage, match="Prepared image"):
        preparation.prepare_evidence_image(original)
