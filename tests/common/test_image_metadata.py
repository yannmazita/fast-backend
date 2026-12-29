import io
import struct
import zlib

import pytest
from PIL import Image, ImageOps, ImageSequence

from src.common.utils.image_metadata import InvalidImageError, strip_metadata
from tests.photos import PNG, SECRET, SIDEWAYS, photo, picture

KINDS = ["JPEG", "PNG", "WEBP"]
ORIENTATION, GPS = 0x0112, 0x8825


def load(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def frames(data: bytes) -> list[bytes]:
    image = Image.open(io.BytesIO(data))
    return [
        frame.convert("RGBA").tobytes()
        + bytes(str(frame.info.get("duration")), "ascii")
        for frame in ImageSequence.Iterator(image)
    ]


VARIANTS = {
    "jpeg": ("JPEG", {}),
    "jpeg-progressive": ("JPEG", {"progressive": True}),
    "jpeg-restart-markers": ("JPEG", {"restart_marker_blocks": 1}),
    "jpeg-gray": ("JPEG", {"image": picture().convert("L")}),
    "jpeg-cmyk": ("JPEG", {"image": picture().convert("CMYK")}),
    "png": ("PNG", {}),
    "png-transparent": ("PNG", {"image": picture("RGBA")}),
    "png-palette": ("PNG", {"image": picture().quantize(16), "transparency": 3}),
    "png-animated": (
        "PNG",
        {"save_all": True, "append_images": [picture(shift=90)], "duration": 80},
    ),
    "webp": ("WEBP", {}),
    "webp-lossless": ("WEBP", {"lossless": True}),
    "webp-transparent": ("WEBP", {"image": picture("RGBA")}),
    "webp-animated": (
        "WEBP",
        {"save_all": True, "append_images": [picture(shift=90)], "duration": 80},
    ),
}


@pytest.mark.parametrize(("kind", "options"), VARIANTS.values(), ids=VARIANTS)
def test_details_go_and_picture_stays(kind, options):
    original = photo(kind, **options)
    assert SECRET in original
    assert load(original).getexif().get_ifd(GPS)

    clean, content_type = strip_metadata(original)

    assert content_type == f"image/{kind.lower()}"
    assert SECRET not in clean
    image = load(clean)
    assert dict(image.getexif()) == {ORIENTATION: SIDEWAYS}
    assert not {"comment", "Comment", "Packed", "xmp"} & image.info.keys()
    assert image.info["icc_profile"] == b"color profile"
    assert image.mode == load(original).mode
    assert frames(clean) == frames(original)
    assert strip_metadata(clean) == (clean, content_type)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("orientation", range(1, 9))
def test_rotation_is_kept(kind, orientation):
    original = photo(kind, orientation)

    clean = load(strip_metadata(original)[0])

    expected = {} if orientation == 1 else {ORIENTATION: orientation}
    assert dict(clean.getexif()) == expected
    assert (
        ImageOps.exif_transpose(clean).tobytes()
        == ImageOps.exif_transpose(load(original)).tobytes()
    )


def test_jpeg_keeps_how_its_colors_are_stored():
    kind, options = VARIANTS["jpeg-cmyk"]

    assert b"\xff\xee\x00\x0eAdobe" in strip_metadata(photo(kind, **options))[0]


def test_webp_header_announces_only_what_is_left():
    sideways, upright = (strip_metadata(photo("WEBP", o))[0] for o in (SIDEWAYS, 1))
    exif, xmp = 0x08, 0x04

    assert sideways[12:16] == upright[12:16] == b"VP8X"
    assert sideways[20] & (exif | xmp) == exif
    assert upright[20] & (exif | xmp) == 0


def test_jpeg_thumbnail_is_removed():
    output = io.BytesIO()
    picture().save(output, "JPEG")
    data = output.getvalue()
    assert data[2:11] == b"\xff\xe0\x00\x10JFIF\0"
    thumbnail = SECRET  # 12 bytes: 2 x 2 pixels
    header = data[6:18] + b"\x02\x02" + thumbnail
    data = (
        data[:2] + b"\xff\xe0" + struct.pack(">H", len(header) + 2) + header + data[20:]
    )

    clean = strip_metadata(data)[0]

    assert clean == output.getvalue()


def test_unknown_chunk_in_webp_frame_is_removed():
    kind, options = VARIANTS["webp-animated"]
    original = strip_metadata(photo(kind, **options))[0]
    start = original.index(b"ANMF")
    (length,) = struct.unpack_from("<I", original, start + 4)
    extra = b"NOTE" + struct.pack("<I", len(SECRET)) + SECRET
    end = start + 8 + length
    data = bytearray(original[:end] + extra + original[end:])
    struct.pack_into("<I", data, start + 4, length + len(extra))
    struct.pack_into("<I", data, 4, len(data) - 8)

    assert strip_metadata(bytes(data))[0] == original


@pytest.mark.parametrize("kind", KINDS)
def test_incomplete_images_are_rejected(kind):
    clean = strip_metadata(photo(kind))[0]

    for length in range(len(clean)):
        with pytest.raises(InvalidImageError):
            strip_metadata(clean[:length])


@pytest.mark.parametrize("kind", KINDS)
def test_damaged_images_raise_only_the_expected_error(kind):
    original = photo(kind)

    for position in range(0, len(original), 3):
        damaged = bytearray(original)
        damaged[position] ^= 0xFF
        try:
            clean, _ = strip_metadata(bytes(damaged))
        except InvalidImageError:
            continue
        assert strip_metadata(clean)[0] == clean


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
        b"GIF89a" + bytes(20),
        b"\xff\xd8\xff\xd9",
        PNG[:33] + PNG[-12:],  # no picture data
        b"RIFF\x04\0\0\0WEBP",
    ],
)
def test_other_data_is_rejected(data):
    with pytest.raises(InvalidImageError):
        strip_metadata(data)


def test_png_checksum_is_checked():
    broken = bytearray(PNG)
    broken[45] ^= 1
    assert zlib.crc32(broken[37:-16]) != zlib.crc32(PNG[37:-16])

    with pytest.raises(InvalidImageError):
        strip_metadata(bytes(broken))
