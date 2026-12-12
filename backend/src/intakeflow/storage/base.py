"""Document storage abstraction.

Keys are content-addressed (`<tenant>/<sha256[:2]>/<sha256>`), so writing the
same bytes twice is idempotent and a file written before a failed database
transaction is harmless: it is unreferenced and the orphan sweep removes it.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


class StorageError(Exception):
    """The storage backend could not complete the operation."""


@dataclass(frozen=True)
class StoredObject:
    backend: str
    key: str
    size_bytes: int


class Storage(Protocol):
    backend: str

    def put(self, key: str, data: bytes) -> StoredObject: ...

    def read(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...

    def iter_keys(self) -> Iterator[tuple[str, datetime]]:
        """Yield (key, modified_at UTC) for every stored object."""
        ...


def content_key(tenant_id: str, sha256: str) -> str:
    return f"{tenant_id}/{sha256[:2]}/{sha256}"
