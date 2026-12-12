"""Import every ORM model so SQLAlchemy can resolve cross-module foreign keys.

Any process entry point (API, worker, migrations, scripts) imports this.
`tests/test_migrations.py` checks that every table in the migrations is
registered here.
"""

from intakeflow.audit import models as audit_models
from intakeflow.core import idempotency
from intakeflow.delivery import models as delivery_models
from intakeflow.documents import models as document_models
from intakeflow.evaluation import models as evaluation_models
from intakeflow.extraction import models as extraction_models
from intakeflow.identity import models as identity_models
from intakeflow.integrations import models as integration_models
from intakeflow.jobs import models as job_models
from intakeflow.mortgage import (
    improvement_models,
    learning_models,
    rules_models,
    temporal_models,
)
from intakeflow.mortgage import models as mortgage_models
from intakeflow.operations import models as operations_models
from intakeflow.partner_sim import models as partner_sim_models
from intakeflow.reviews import models as review_models
from intakeflow.schemas import models as schema_models
from intakeflow.usage import models as usage_models

__all__ = [
    "audit_models",
    "delivery_models",
    "document_models",
    "evaluation_models",
    "extraction_models",
    "idempotency",
    "identity_models",
    "improvement_models",
    "integration_models",
    "job_models",
    "learning_models",
    "mortgage_models",
    "operations_models",
    "partner_sim_models",
    "review_models",
    "rules_models",
    "schema_models",
    "temporal_models",
    "usage_models",
]
