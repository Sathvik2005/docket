"""Permission catalog and built-in roles.

Authorization always checks permission codes, never role names, so roles can
be reshaped without touching endpoint code. This catalog is synced into the
database by the migration and by `seed`; role grants live in the database.
"""

from enum import StrEnum


class Permission(StrEnum):
    DOCUMENTS_READ = "documents:read"
    DOCUMENTS_UPLOAD = "documents:upload"
    DOCUMENTS_DOWNLOAD = "documents:download"
    DOCUMENTS_REPROCESS = "documents:reprocess"
    DOCUMENTS_ARCHIVE = "documents:archive"
    REVIEWS_READ = "reviews:read"
    REVIEWS_DECIDE = "reviews:decide"
    REVIEWS_ASSIGN = "reviews:assign"
    REVIEWS_OVERRIDE_VALIDATION = "reviews:override_validation"
    SCHEMAS_READ = "schemas:read"
    SCHEMAS_MANAGE = "schemas:manage"
    INTEGRATIONS_READ = "integrations:read"
    INTEGRATIONS_MANAGE = "integrations:manage"
    EVENTS_READ = "events:read"
    EVENTS_READ_PAYLOAD = "events:read_payload"
    EVENTS_REPLAY = "events:replay"
    DELIVERIES_READ = "deliveries:read"
    DELIVERIES_REPLAY = "deliveries:replay"
    OPERATIONS_READ = "operations:read"
    OPERATIONS_RECONCILE = "operations:reconcile"
    AUDIT_READ = "audit:read"
    USERS_READ = "users:read"
    USERS_MANAGE = "users:manage"
    DEMO_MANAGE = "demo:manage"
    CASES_READ = "cases:read"
    CASES_MANAGE = "cases:manage"
    KNOWLEDGE_READ = "knowledge:read"
    KNOWLEDGE_MANAGE = "knowledge:manage"
    LEGAL_MANAGE = "legal:manage"
    IMPROVEMENT_READ = "improvement:read"
    IMPROVEMENT_PROPOSE = "improvement:propose"
    IMPROVEMENT_APPROVE = "improvement:approve"
    AI_READ = "ai:read"
    AI_BUILD_DATASETS = "ai:build_datasets"
    AI_EXPORT_DATA = "ai:export_data"
    RULES_READ = "rules:read"
    RULES_AUTHOR = "rules:author"
    RULES_APPROVE = "rules:approve"
    WORKFLOWS_EXECUTE = "workflows:execute"
    MORTGAGE_EVENTS_RECORD = "mortgage_events:record"
    MORTGAGE_EVENTS_RECORD_SENSITIVE = "mortgage_events:record_sensitive"
    MORTGAGE_EVENTS_VERIFY = "mortgage_events:verify"
    MORTGAGE_EVENTS_READ_SENSITIVE = "mortgage_events:read_sensitive"


P = Permission

_REVIEWER = {
    P.DOCUMENTS_READ,
    P.DOCUMENTS_DOWNLOAD,
    P.REVIEWS_READ,
    P.REVIEWS_DECIDE,
    P.SCHEMAS_READ,
    P.CASES_READ,
    P.KNOWLEDGE_READ,
    P.MORTGAGE_EVENTS_VERIFY,
    P.MORTGAGE_EVENTS_READ_SENSITIVE,
    P.RULES_READ,
    P.IMPROVEMENT_READ,
}

# Segregation of duties: the administrator configures the system but cannot
# decide reviews or replay deliveries. Granting themselves another role is
# possible but audited.
BUILTIN_ROLES: dict[str, tuple[str, frozenset[Permission]]] = {
    "administrator": (
        "Configures schemas, validation policies, integrations and access",
        frozenset(
            {
                P.SCHEMAS_READ,
                P.SCHEMAS_MANAGE,
                P.INTEGRATIONS_READ,
                P.INTEGRATIONS_MANAGE,
                P.USERS_READ,
                P.USERS_MANAGE,
                P.AUDIT_READ,
                P.DOCUMENTS_READ,
                P.REVIEWS_READ,
                P.EVENTS_READ,
                P.DELIVERIES_READ,
                P.OPERATIONS_READ,
                P.DEMO_MANAGE,
                P.CASES_READ,
                P.KNOWLEDGE_READ,
                P.KNOWLEDGE_MANAGE,
                P.RULES_READ,
                P.RULES_AUTHOR,
                P.AI_READ,
                P.AI_BUILD_DATASETS,
                P.IMPROVEMENT_READ,
                P.IMPROVEMENT_PROPOSE,
                P.LEGAL_MANAGE,
                P.AI_EXPORT_DATA,
            }
        ),
    ),
    "intake_operator": (
        "Submits and monitors incoming documents",
        frozenset(
            {
                P.DOCUMENTS_READ,
                P.DOCUMENTS_UPLOAD,
                P.DOCUMENTS_DOWNLOAD,
                P.DOCUMENTS_REPROCESS,
                P.DOCUMENTS_ARCHIVE,
                P.OPERATIONS_READ,
                P.CASES_READ,
                P.CASES_MANAGE,
                P.KNOWLEDGE_READ,
                P.MORTGAGE_EVENTS_RECORD,
                P.RULES_READ,
                P.WORKFLOWS_EXECUTE,
            }
        ),
    ),
    "reviewer": ("Corrects extracted fields and approves or rejects records", frozenset(_REVIEWER)),
    "senior_reviewer": (
        "Reviewer who may assign tasks and override failed validations with a reason",
        frozenset(
            _REVIEWER
            | {
                P.REVIEWS_ASSIGN,
                P.REVIEWS_OVERRIDE_VALIDATION,
                P.MORTGAGE_EVENTS_RECORD,
                P.MORTGAGE_EVENTS_RECORD_SENSITIVE,
                P.RULES_APPROVE,
                P.IMPROVEMENT_APPROVE,
            }
        ),
    ),
    "integration_operator": (
        "Investigates delivery failures and replays eligible events",
        frozenset(
            {
                P.DOCUMENTS_READ,
                P.INTEGRATIONS_READ,
                P.EVENTS_READ,
                P.EVENTS_READ_PAYLOAD,
                P.EVENTS_REPLAY,
                P.DELIVERIES_READ,
                P.DELIVERIES_REPLAY,
                P.OPERATIONS_READ,
                P.OPERATIONS_RECONCILE,
                P.CASES_READ,
            }
        ),
    ),
}
