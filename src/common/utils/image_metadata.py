# src.common.utils.image_metadata
"""Removes hidden details, such as the place a photo was taken, from images.

JPEG, PNG and WebP files are series of labelled blocks. Only the blocks needed
to show the picture are copied, so the pixels stay exactly the same and memory
use stays close to the file size. Re-encoding would need several hundred MB for
a large photo.

The only detail that is kept is the rotation: without it, many phone photos
would be shown sideways.
"""

import re
import struct
import zlib
from collections.abc import Callable, Iterator

_ORIENTATION_TAG = 0x0112
_SHORT = 3
_EXIF_HEADER = b"Exif\0\0"

_JPEG_SIGNATURE = b"\xff\xd8\xff"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# A 0xFF byte in compressed data is followed by 0x00 or a restart marker.
_JPEG_MARKER = re.compile(rb"\xff[^\x00\xff\xd0-\xd7]")
_JPEG_END = 0xD9
_JPEG_SCAN = 0xDA
_JPEG_APP0, _JPEG_APP1, _JPEG_APP2, _JPEG_APP14 = 0xE0, 0xE1, 0xE2, 0xEE
_JPEG_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
# Frames, Huffman and arithmetic tables, line count, quantization tables,
# restart interval.
_JPEG_KEPT = _JPEG_FRAMES | {0xC4, 0xCC, 0xDC, 0xDB, 0xDD, _JPEG_SCAN}

_PNG_KEPT = frozenset(
    {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS"}
    | {b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB", b"cICP", b"mDCV", b"cLLI"}
    | {b"bKGD", b"pHYs"}
    | {b"acTL", b"fcTL", b"fdAT"}  # animation
)

_WEBP_IMAGES = frozenset({b"VP8 ", b"VP8L", b"ANMF"})
_WEBP_KEPT = _WEBP_IMAGES | {b"VP8X", b"ALPH", b"ANIM", b"ICCP"}
_WEBP_EXIF_FLAG = 0x08
_WEBP_XMP_FLAG = 0x04
_WEBP_FRAME_HEADER_SIZE = 16


class InvalidImageError(ValueError):
    """The data is not a complete JPEG, PNG or WebP image."""


def strip_metadata(data: bytes) -> tuple[bytes, str]:
    """Return the image without hidden details, and its real content type.

    Cleaning a clean image returns the same bytes.

    Raises:
        InvalidImageError: If the data is damaged or has another format.
    """
    strip: Callable[[bytes], bytes]
    if data.startswith(_JPEG_SIGNATURE):
        strip, content_type = _strip_jpeg, "image/jpeg"
    elif data.startswith(_PNG_SIGNATURE):
        strip, content_type = _strip_png, "image/png"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        strip, content_type = _strip_webp, "image/webp"
    else:
        raise InvalidImageError("Unknown image format.")

    try:
        return strip(data), content_type
    except (struct.error, IndexError) as exc:
        raise InvalidImageError("The image is incomplete.") from exc


def _orientation(exif: bytes) -> int:
    """Return the rotation stored in EXIF data; 1 means none."""
    exif = exif.removeprefix(_EXIF_HEADER)
    order = {b"II": "<", b"MM": ">"}.get(exif[:2])
    if order is None:
        return 1
    try:
        (directory,) = struct.unpack_from(f"{order}I", exif, 4)
        (count,) = struct.unpack_from(f"{order}H", exif, directory)
        for index in range(count):
            tag, kind, _, value = struct.unpack_from(
                f"{order}HHIH", exif, directory + 2 + index * 12
            )
            if tag == _ORIENTATION_TAG:
                return value if kind == _SHORT and 1 <= value <= 8 else 1
    except struct.error:
        pass
    return 1


def _rotation_only_exif(exif: bytes) -> bytes:
    """Return EXIF data with only the rotation, or nothing if there is none."""
    orientation = _orientation(exif)
    if orientation == 1:
        return b""
    # Header, one directory with one entry, no further directory.
    return struct.pack(
        ">2sHIHHHIHHI", b"MM", 42, 8, 1, _ORIENTATION_TAG, _SHORT, 1, orientation, 0, 0
    )


def _strip_jpeg(data: bytes) -> bytes:
    result = bytearray(data[:2])
    position = 2
    has_frame = has_scan = False

    while match := _JPEG_MARKER.search(data, position):
        marker = data[match.start() + 1]
        if marker == _JPEG_END:
            if not (has_frame and has_scan):
                break
            # Phones append videos and further pictures after the end.
            return bytes(result + b"\xff\xd9")

        start = match.end()
        (length,) = struct.unpack_from(">H", data, start)
        position = start + length
        if length < 2 or position > len(data):
            break

        payload = _clean_jpeg_segment(marker, data[start + 2 : position])
        if payload is not None:
            result += struct.pack(">BBH", 0xFF, marker, len(payload) + 2) + payload

        has_frame |= marker in _JPEG_FRAMES
        if marker == _JPEG_SCAN:
            has_scan = True
            following = _JPEG_MARKER.search(data, position)
            if following is None:
                break
            result += data[position : following.start()]
            position = following.start()

    raise InvalidImageError("The JPEG image is incomplete.")


def _clean_jpeg_segment(marker: int, payload: bytes) -> bytes | None:
    """Return what to keep of a segment, or None to drop it."""
    if marker in _JPEG_KEPT:
        return payload
    if marker == _JPEG_APP0 and payload.startswith(b"JFIF\0") and len(payload) >= 14:
        return payload[:12] + b"\0\0"  # without the thumbnail
    if marker == _JPEG_APP1 and payload.startswith(_EXIF_HEADER):
        exif = _rotation_only_exif(payload)
        return _EXIF_HEADER + exif if exif else None
    if marker == _JPEG_APP2 and payload.startswith(b"ICC_PROFILE\0"):
        return payload
    if marker == _JPEG_APP14 and payload.startswith(b"Adobe"):
        return payload[:12]  # tells how the colors are stored
    return None


def _strip_png(data: bytes) -> bytes:
    result = bytearray(_PNG_SIGNATURE)
    position = len(_PNG_SIGNATURE)
    seen = set()

    while True:
        length, kind = struct.unpack_from(">I4s", data, position)
        end = position + 12 + length
        if end > len(data) or (not seen and kind != b"IHDR"):
            raise InvalidImageError("The PNG image is damaged.")
        seen.add(kind)

        if kind in _PNG_KEPT:
            (checksum,) = struct.unpack_from(">I", data, end - 4)
            if zlib.crc32(data[position + 4 : end - 4]) != checksum:
                raise InvalidImageError("The PNG image is damaged.")
            result += data[position:end]
        elif kind == b"eXIf":
            exif = _rotation_only_exif(data[position + 8 : end - 4])
            if exif:
                result += struct.pack(">I", len(exif)) + kind + exif
                result += struct.pack(">I", zlib.crc32(kind + exif))

        if kind == b"IEND":
            break
        position = end

    if b"IDAT" not in seen:
        raise InvalidImageError("The PNG image has no picture.")
    return bytes(result)


def _strip_webp(data: bytes) -> bytes:
    (size,) = struct.unpack_from("<I", data, 4)
    if size + 8 > len(data):
        raise InvalidImageError("The WebP image is incomplete.")

    body = bytearray()
    has_picture = has_rotation = False
    for kind, payload in _webp_chunks(data[12 : size + 8]):
        if kind == b"EXIF":
            payload = _rotation_only_exif(payload)
            if not payload:
                continue
            has_rotation = True
        elif kind not in _WEBP_KEPT:
            continue
        elif kind == b"ANMF":
            payload = _clean_webp_frame(payload)
        has_picture |= kind in _WEBP_IMAGES
        body += _webp_chunk(kind, payload)

    if not has_picture:
        raise InvalidImageError("The WebP image has no picture.")
    if body.startswith(b"VP8X"):
        # The first byte after the chunk header tells which chunks exist.
        body[8] &= ~(_WEBP_EXIF_FLAG | _WEBP_XMP_FLAG)
        body[8] |= _WEBP_EXIF_FLAG if has_rotation else 0
    return b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + bytes(body)


def _clean_webp_frame(payload: bytes) -> bytes:
    """Return an animation frame without chunks that are not the picture."""
    header, chunks = (
        payload[:_WEBP_FRAME_HEADER_SIZE],
        payload[_WEBP_FRAME_HEADER_SIZE:],
    )
    return header + b"".join(
        _webp_chunk(kind, content)
        for kind, content in _webp_chunks(chunks)
        if kind in (b"ALPH", b"VP8 ", b"VP8L")
    )


def _webp_chunks(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    position = 0
    while position < len(data):
        kind, length = struct.unpack_from("<4sI", data, position)
        start = position + 8
        if start + length > len(data):
            raise InvalidImageError("The WebP image is incomplete.")
        yield kind, data[start : start + length]
        position = start + length + length % 2


def _webp_chunk(kind: bytes, payload: bytes) -> bytes:
    padding = b"\0" * (len(payload) % 2)
    return struct.pack("<4sI", kind, len(payload)) + payload + padding
