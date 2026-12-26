"""Look into a large remote ZIP with range requests, without downloading all of it.

python tools/discovery/remote_zip.py URL                    list the files
"""

import io
import sys
import zipfile

import httpx
from fetch import AGENT


class Remote(io.RawIOBase):
    def __init__(self, url: str) -> None:
        self.client = httpx.Client(headers={"User-Agent": AGENT}, timeout=120)
        self.url, self.at, self.loaded = url, 0, 0
        self.size = int(self.client.head(url).headers["content-length"])

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.at

    def seek(self, offset: int, whence: int = 0) -> int:
        self.at = offset + (0, self.at, self.size)[whence]
        return self.at

    def readinto(self, buffer) -> int:  # type: ignore[no-untyped-def]
        if self.at >= self.size:
            return 0
        end = min(self.size, self.at + len(buffer)) - 1
        answer = self.client.get(self.url, headers={"Range": f"bytes={self.at}-{end}"})
        if answer.status_code != 206:
            raise OSError(f"no range support: {answer.status_code}")
        buffer[: len(answer.content)] = answer.content
        self.at += len(answer.content)
        self.loaded += len(answer.content)
        return len(answer.content)


if __name__ == "__main__":
    remote = Remote(sys.argv[1])
    archive = zipfile.ZipFile(io.BufferedReader(remote, 1 << 20))
    for entry in archive.infolist():
        print(entry.filename, entry.file_size, entry.compress_size, entry.date_time)
    print("loaded", remote.loaded, "of", remote.size)
