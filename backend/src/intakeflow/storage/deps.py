from typing import Annotated

from fastapi import Depends

from intakeflow.core.config import Settings, get_settings
from intakeflow.storage.base import Storage
from intakeflow.storage.local import LocalFileStorage


def get_storage(settings: Annotated[Settings, Depends(get_settings)]) -> Storage:
    return LocalFileStorage(settings.storage_dir)


def storage_from_settings() -> Storage:
    return LocalFileStorage(get_settings().storage_dir)
