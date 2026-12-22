"""
dynamodb_provisioner.py — Clone all DynamoDB tables from source to target environment.
"""
from __future__ import annotations

from ..common.constants import TENANT_TABLES, ResourceType, tenant_table_name
from ..common.exceptions import SourceResourceNotFoundError
from ..common.models import EnvironmentModel, ResourceRecord
from ..common.utils import retry
from .base import BaseProvisioner


class DynamoDBProvisioner(BaseProvisioner):
    """Creates a dedicated copy of each tenant table (schema only) for the new environment."""

    resource_type = ResourceType.DYNAMODB_TABLE

    def _create(self, env: EnvironmentModel) -> ResourceRecord:
        """Create a dedicated, empty copy of every tenant table for this environment."""
        # Tables live where the tenant Lambdas read them (DYNAMODB_REGION = source_region).
        ddb = self.get_source_client("dynamodb")

        created: list[str] = []
        skipped: list[str] = []
        missing: list[str] = []
        mapping: dict[str, str] = {}

        for base in TENANT_TABLES:
            target = tenant_table_name(env.target_env_name, base)
            try:
                schema = ddb.describe_table(TableName=base)["Table"]  # type: ignore[attr-defined]
            except ddb.exceptions.ResourceNotFoundException:  # type: ignore[attr-defined]
                self.logger.warning("Base table missing, not cloned", extra={"table": base})
                missing.append(base)
                continue

            mapping[base] = target
            try:
                ddb.describe_table(TableName=target)  # type: ignore[attr-defined]
                skipped.append(target)
                continue
            except ddb.exceptions.ResourceNotFoundException:  # type: ignore[attr-defined]
                pass

            self.logger.info("Creating tenant table", extra={"source": base, "target": target})
            self._create_table(ddb, schema, target, env)
            created.append(target)

        for table_name in created:
            self._wait_active(ddb, table_name)

        if not mapping:
            raise SourceResourceNotFoundError(
                "None of the base tenant tables exist in the source region",
                resource_type=str(self.resource_type),
            )

        env.dynamodb_table_names = mapping

        return ResourceRecord(
            resource_type=self.resource_type,
            source_id=env.source_env_name,
            target_id=",".join(sorted(mapping.values())),
            target_arn="",
            metadata={"created": created, "skipped": skipped, "missing": missing},
        )

    @retry(max_attempts=3, delay_seconds=2.0)
    def _create_table(self, ddb: object, schema: dict, target_name: str, env: EnvironmentModel) -> None:
        """Create a single DynamoDB table from a source schema."""
        kwargs: dict = {
            "TableName": target_name,
            "AttributeDefinitions": schema["AttributeDefinitions"],
            "KeySchema": schema["KeySchema"],
            "BillingMode": "PAY_PER_REQUEST",
            "Tags": [
                {"Key": "tenant", "Value": env.target_env_name},
                {"Key": "managed-by", "Value": "cloning-platform"},
            ],
        }
        # Preserve GSIs if defined
        if schema.get("GlobalSecondaryIndexes"):
            kwargs["GlobalSecondaryIndexes"] = [
                {
                    "IndexName": gsi["IndexName"],
                    "KeySchema": gsi["KeySchema"],
                    "Projection": gsi["Projection"],
                }
                for gsi in schema["GlobalSecondaryIndexes"]
            ]
        ddb.create_table(**kwargs)  # type: ignore[attr-defined]

    def _wait_active(self, ddb: object, table_name: str) -> None:
        waiter = ddb.get_waiter("table_exists")  # type: ignore[attr-defined]
        waiter.wait(TableName=table_name, WaiterConfig={"Delay": 5, "MaxAttempts": 24})
        self.logger.info("Table ACTIVE", extra={"table": table_name})

    def validate(self, record: ResourceRecord) -> bool:
        return True
