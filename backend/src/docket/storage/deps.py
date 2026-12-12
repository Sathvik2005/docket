from typing import Annotated

from fastapi import Depends

from docket.core.config import Settings, get_settings
from docket.storage.base import Storage
from docket.storage.local import LocalFileStorage


def get_storage(settings: Annotated[Settings, Depends(get_settings)]) -> Storage:
    return LocalFileStorage(settings.storage_dir)


def storage_from_settings() -> Storage:
    return LocalFileStorage(get_settings().storage_dir)
