"""Import every ORM model so SQLAlchemy can resolve cross-module foreign keys.

Any process entry point (API, worker, migrations, scripts) imports this.
`tests/test_migrations.py` checks that every table in the migrations is
registered here.
"""

from docket.audit import models as audit_models
from docket.core import idempotency
from docket.delivery import models as delivery_models
from docket.documents import models as document_models
from docket.evaluation import models as evaluation_models
from docket.extraction import models as extraction_models
from docket.identity import models as identity_models
from docket.integrations import models as integration_models
from docket.jobs import models as job_models
from docket.mortgage import (
    improvement_models,
    learning_models,
    rules_models,
    temporal_models,
)
from docket.mortgage import models as mortgage_models
from docket.operations import models as operations_models
from docket.partner_sim import models as partner_sim_models
from docket.reviews import models as review_models
from docket.schemas import models as schema_models
from docket.usage import models as usage_models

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
