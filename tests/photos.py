"""Generated photos with hidden details, for tests.

Do not import application settings here: tests/features/conftest.py must set the
environment first.
"""

import io

from PIL import Image
from PIL.PngImagePlugin import PngInfo

# A transparent picture of one pixel.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360606060000000050001a5f645400000000049454e44ae426082"
)

SECRET = b"SECRET-PLACE"
SIDEWAYS = 6
_ORIENTATION, _MAKE, _GPS = 0x0112, 0x010F, 0x8825


def picture(mode: str = "RGB", shift: int = 0) -> Image.Image:
    """A small picture without symmetry, so that rotations are visible."""
    image = Image.new(mode, (48, 32))
    for x in range(48):
        for y in range(32):
            color = ((x * 5 + shift) % 256, y * 8, (x + y) * 3)
            image.putpixel((x, y), color + ((x * 4,) if mode == "RGBA" else ()))
    return image


def exif(orientation: int = SIDEWAYS) -> Image.Exif:
    data = Image.Exif()
    data[_ORIENTATION] = orientation
    data[_MAKE] = SECRET.decode()
    gps = data.get_ifd(_GPS)
    gps[1], gps[2] = "N", (50.0, 51.0, 0.0)
    return data


def photo(kind: str, orientation: int = SIDEWAYS, **options) -> bytes:
    """A photo with a place, a camera, comments and data after its end."""
    output = io.BytesIO()
    options = {"exif": exif(orientation), "icc_profile": b"color profile"} | options
    if kind == "JPEG":
        options |= {"comment": SECRET, "xmp": SECRET, "quality": 90}
    elif kind == "PNG":
        info = PngInfo()
        info.add_text("Comment", SECRET.decode())
        info.add_itxt("XML:com.adobe.xmp", SECRET.decode())
        info.add_text("Packed", SECRET.decode(), zip=True)
        options |= {"pnginfo": info}
    else:
        options |= {"xmp": SECRET}
    image = options.pop("image", None) or picture()
    image.save(output, kind, **options)
    return output.getvalue() + b"video " + SECRET
