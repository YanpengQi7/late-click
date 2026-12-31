"""Just enough PNG to draw the fake screen and read it back: 8-bit RGB, no filters."""
import struct
import zlib


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def encode(width, height, rows):
    """rows: one bytes object of width * 3 per line."""
    raw = b"".join(b"\0" + row for row in rows)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(raw, 1)) + _chunk(b"IEND", b""))


def decode(data):
    """Reads a PNG made by encode(). Returns (width, height, rows)."""
    at, width, height, packed = 8, 0, 0, b""
    while at < len(data):
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        body = data[at + 8:at + 8 + size]
        if kind == b"IHDR":
            width, height = struct.unpack(">II", body[:8])
        elif kind == b"IDAT":
            packed += body
        at += size + 12
    raw, line = zlib.decompress(packed), width * 3 + 1
    return width, height, [raw[y * line + 1:(y + 1) * line] for y in range(height)]


def box(rows, x, y, half=20):
    """The pixels around a point, to compare two frames at the place of a click."""
    return [row[max(0, x - half) * 3:(x + half) * 3] for row in rows[max(0, y - half):y + half]]


def band(rows, y, half=20):
    """The lines around a point over the whole width, to compare the whole row of a click in two frames."""
    return rows[max(0, y - half):y + half]
