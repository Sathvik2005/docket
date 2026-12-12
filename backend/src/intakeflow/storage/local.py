import os
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from intakeflow.storage.base import StorageError, StoredObject


class LocalFileStorage:
    """Filesystem adapter. Writes are atomic (temp file, fsync, rename)."""

    backend = "local"

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise StorageError("invalid storage key")
        return path

    def put(self, key: str, data: bytes) -> StoredObject:
        path = self._path(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size == len(data):
                return StoredObject(self.backend, key, len(data))
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, path)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
        except OSError as exc:
            raise StorageError(type(exc).__name__) from exc
        return StoredObject(self.backend, key, len(data))

    def read(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except OSError as exc:
            raise StorageError(type(exc).__name__) from exc

    def delete(self, key: str) -> None:
        try:
            self._path(key).unlink(missing_ok=True)
        except OSError as exc:
            raise StorageError(type(exc).__name__) from exc

    def iter_keys(self) -> Iterator[tuple[str, datetime]]:
        if not self.root.exists():
            return
        for p in self.root.rglob("*"):
            if p.is_file() and not p.name.startswith("."):
                mtime = datetime.fromtimestamp(p.stat().st_mtime, UTC)
                yield p.relative_to(self.root).as_posix(), mtime
