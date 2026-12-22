"""
constants.py — Enumerations for the cloning platform.
"""
from enum import Enum


class EnvironmentStatus(str, Enum):
    PENDING = "PENDING"
    STARTED = "STARTED"
    IN_PROGRESS = "IN_PROGRESS"
    ACTIVE = "ACTIVE"
    FAILED = "FAILED"
    ROLLED_BACK = "ROLLED_BACK"


class ResourceStatus(str, Enum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class ResourceType(str, Enum):
    IAM_ROLE = "IAM_ROLE"
    DYNAMODB_TABLE = "DYNAMODB_TABLE"
    SEED_DATA = "SEED_DATA"
    SECRET = "SECRET"
    COGNITO_USER_POOL = "COGNITO_USER_POOL"
    COGNITO_APP_CLIENT = "COGNITO_APP_CLIENT"
    LAMBDA_FUNCTION = "LAMBDA_FUNCTION"
    API_GATEWAY = "API_GATEWAY"
    APPSYNC_API = "APPSYNC_API"
    AMPLIFY_BRANCH = "AMPLIFY_BRANCH"
    S3_FRONTEND = "S3_FRONTEND"


class ProvisionStep(str, Enum):
    VALIDATE_SUBSCRIBER = "VALIDATE_SUBSCRIBER"
    PROVISION_IAM = "PROVISION_IAM"
    PROVISION_DYNAMODB = "PROVISION_DYNAMODB"
    PROVISION_SEED = "PROVISION_SEED"
    PROVISION_SECRETS = "PROVISION_SECRETS"
    PROVISION_COGNITO = "PROVISION_COGNITO"
    PROVISION_LAMBDA = "PROVISION_LAMBDA"
    PROVISION_API_GATEWAY = "PROVISION_API_GATEWAY"
    PROVISION_APPSYNC = "PROVISION_APPSYNC"
    PROVISION_AMPLIFY = "PROVISION_AMPLIFY"
    PROVISION_S3_FRONTEND = "PROVISION_S3_FRONTEND"
    HEALTH_CHECK = "HEALTH_CHECK"
    MARK_ACTIVE = "MARK_ACTIVE"


# Base DynamoDB tables that hold per-customer data. Each tenant gets its own
# copy named "<target_env_name>-<base name>" (schema only, no data), so tenants
# never share user, staff, assessment or clinical result records.
TENANT_TABLES: tuple[str, ...] = (
    "CatEncounter_Users_Table",
    "catEncounter_Membership_Table",
    "catEncounter_StaffTable",
    "Thought_Table",
    "Picture_Table",
    "catEncounter_Event_Table",
    "Event_Landing_Notes",
    "Member_Landing_Notes",
    "Staff_Landing_Notes",
    "catEncounter_Dashboard_MessageBoard",
    "CheckIn_Table",
    "StaffCheckIn_Table",
    "CatEncounter_RecommendedEvent",
    "catEncourageStaffAssignments",
    "Catalyst_CompConfig",
    "memberAssessments",
    "CatalystEngageBHAResults",
    "memberPlans",
    "FeelingMeter",
    "CatalystEngageContactUstable",
    "HeartRhythm_User_Table",
    "HeartRhythm_Prescriptions_Table",
    "HeartRhythm_Results_Table",
    "Heart_Rhythm_Transaction_Log",
    "HeartRhythm_Prescriptions_History_Table",
)


def tenant_table_name(target_env_name: str, base_table: str) -> str:
    """Physical table name for a tenant's copy of a base table."""
    return f"{target_env_name}-{base_table}"
