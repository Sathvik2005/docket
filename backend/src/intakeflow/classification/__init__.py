"""Six-decision document classification engine (design doc 05).

Pure library: no database, no HTTP. The public contract is
``classify_package(pages, profiles, policy) -> ClassifiedInventory``.
"""

from intakeflow.classification.engine import (
    ENGINE_VERSION,
    ConservationError,
    InputError,
    classify_package,
    config_hash,
)
from intakeflow.classification.models import ClassifiedInventory, PageInput
from intakeflow.classification.policy import DEFAULT_POLICY, Policy
from intakeflow.classification.profiles import (
    KnowledgeProfile,
    ProfileError,
    ProfileSet,
    load_default_profiles,
)

__all__ = [
    "DEFAULT_POLICY",
    "ENGINE_VERSION",
    "ClassifiedInventory",
    "ConservationError",
    "InputError",
    "KnowledgeProfile",
    "PageInput",
    "Policy",
    "ProfileError",
    "ProfileSet",
    "classify_package",
    "config_hash",
    "load_default_profiles",
]
