"""Reading import bundles: recd.json plus the files it points at (previews, library zips).

A bundle can be
  - a directory holding recd.json,
  - a recd.json file (paths in it are relative to its folder),
  - a .zip with recd.json at the top or inside one top-level folder,
  - "-": a zip or a bare recd.json on stdin, for `docker compose exec -T recd recd import - < bundle.zip`.
"""

import io
import sys
import zipfile
from pathlib import Path, PurePosixPath

MANIFEST = "recd.json"
MAX_FILE = 64 * 1024 * 1024   # per file; a library zip with 3D models is a few MB at most


class BundleError(Exception):
    pass


class Bundle:
    name: str

    def manifest(self) -> bytes:
        raise NotImplementedError

    def read(self, path: str) -> bytes:
        raise NotImplementedError

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class DirBundle(Bundle):
    def __init__(self, root: Path, manifest: str = MANIFEST):
        self.root = root
        self.manifest_name = manifest
        self.name = str(root / manifest)

    def manifest(self) -> bytes:
        return self.root.joinpath(self.manifest_name).read_bytes()

    def read(self, path: str) -> bytes:
        f = self.root / PurePosixPath(path)
        if not f.is_file():
            raise BundleError(f"{path} isn't in the bundle")
        if f.stat().st_size > MAX_FILE:
            raise BundleError(f"{path} is over {MAX_FILE // 2**20} MB")
        return f.read_bytes()


class ZipBundle(Bundle):
    def __init__(self, fileobj, name: str):
        self.name = name
        try:
            self.zf = zipfile.ZipFile(fileobj)
        except zipfile.BadZipFile as e:
            raise BundleError(f"{name} isn't a readable zip: {e}") from None
        names = set(self.zf.namelist())
        if MANIFEST in names:
            self.prefix = ""
        else:
            found = [n for n in names if n.count("/") == 1 and n.endswith("/" + MANIFEST)]
            if len(found) != 1:
                raise BundleError(f"{name} has no {MANIFEST} at the top or in a single top-level folder")
            self.prefix = found[0].removesuffix(MANIFEST)

    def manifest(self) -> bytes:
        return self.read(MANIFEST)

    def read(self, path: str) -> bytes:
        try:
            info = self.zf.getinfo(self.prefix + path)
        except KeyError:
            raise BundleError(f"{path} isn't in the bundle") from None
        if info.file_size > MAX_FILE:
            raise BundleError(f"{path} is over {MAX_FILE // 2**20} MB")
        return self.zf.read(info)

    def close(self) -> None:
        self.zf.close()


class BytesBundle(Bundle):
    """A bare recd.json from stdin: no files can come with it."""

    def __init__(self, data: bytes):
        self.data = data
        self.name = "stdin"

    def manifest(self) -> bytes:
        return self.data

    def read(self, path: str) -> bytes:
        raise BundleError(f"{path}: a recd.json on stdin can't carry files; send a zip bundle instead")


def open_bundle(source: str, stdin=None) -> Bundle:
    if source == "-":
        data = (stdin or sys.stdin.buffer).read()
        if data.startswith(b"PK\x03\x04"):
            return ZipBundle(io.BytesIO(data), "stdin")
        return BytesBundle(data)
    path = Path(source)
    if path.is_dir():
        if not (path / MANIFEST).is_file():
            raise BundleError(f"{path} has no {MANIFEST}")
        return DirBundle(path)
    if not path.is_file():
        raise BundleError(f"{path} doesn't exist")
    if zipfile.is_zipfile(path):
        return ZipBundle(path, str(path))
    return DirBundle(path.parent, path.name)
