import pytest

from intakeflow.classification import ProfileSet, load_default_profiles


@pytest.fixture(scope="session")
def profiles() -> ProfileSet:
    return load_default_profiles()
