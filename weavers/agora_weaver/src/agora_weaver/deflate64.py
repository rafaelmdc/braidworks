"""Read zip members compressed with Deflate64 (method 9), as AGORA2's archive is.

Python's ``zipfile`` lists such members but cannot decompress them. ``inflate64`` does the
decompression; this finds the member's bytes and checks its size and checksum, as
``zipfile`` does for the methods it knows.
"""

from __future__ import annotations

import io
import struct
import zipfile
import zlib
from typing import IO

import inflate64

DEFLATE64 = 9
_CHUNK = 1 << 16
_LOCAL_HEADER = struct.Struct("<4s22xHH")  # signature … name length, extra length


class _Deflate64Reader(io.RawIOBase):
    def __init__(self, archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> None:
        super().__init__()
        self._file = archive.fp
        self._name = info.filename
        self._file.seek(info.header_offset)
        signature, name, extra = _LOCAL_HEADER.unpack(self._file.read(_LOCAL_HEADER.size))
        if signature != b"PK\x03\x04":
            raise zipfile.BadZipFile(f"bad local header for {info.filename!r}")
        self._position = info.header_offset + _LOCAL_HEADER.size + name + extra
        self._left = info.compress_size
        self._size, self._crc = info.file_size, info.CRC
        self._seen, self._running = 0, 0
        self._inflater = inflate64.Inflater()
        self._buffer = b""

    def readable(self) -> bool:
        return True

    def readinto(self, target) -> int:
        while not self._buffer and self._left:
            self._file.seek(self._position)  # the archive's other members share the file
            data = self._file.read(min(_CHUNK, self._left))
            if not data:
                raise zipfile.BadZipFile(f"{self._name!r} is cut short")
            self._position += len(data)
            self._left -= len(data)
            try:
                self._buffer = self._inflater.inflate(data)
            except Exception as exc:
                raise zipfile.BadZipFile(f"{self._name!r} cannot be decompressed") from exc
            self._seen += len(self._buffer)
            self._running = zlib.crc32(self._buffer, self._running)
        if not self._buffer:
            if self._seen != self._size or self._running != self._crc:
                raise zipfile.BadZipFile(f"bad checksum for {self._name!r}")
            return 0
        count = min(len(target), len(self._buffer))
        target[:count] = self._buffer[:count]
        self._buffer = self._buffer[count:]
        return count


def open_member(archive: zipfile.ZipFile, name: str) -> IO[bytes]:
    """``archive.open(name)``, also for a Deflate64 member."""
    info = archive.getinfo(name)
    if info.compress_type != DEFLATE64:
        return archive.open(info)
    return io.BufferedReader(_Deflate64Reader(archive, info))
