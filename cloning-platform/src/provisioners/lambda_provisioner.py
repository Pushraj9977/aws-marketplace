"""
lambda_provisioner.py — Clone Lambda functions from source to target environment.
Downloads source code package and deploys new functions with updated env vars.
Preserves all source environment variables (e.g. CF_SIGNED_URL_PRIVATE_KEY) while
applying per-tenant overrides.
"""
from __future__ import annotations

import tempfile
import urllib.request
from pathlib import Path

from ..common.base_resources import clone_function_name, is_base_function
from ..common.constants import ResourceType
from ..common.exceptions import SourceResourceNotFoundError
from ..common.models import EnvironmentModel, ResourceRecord
from ..common.utils import build_lambda_arn, merge_env_vars, retry
from .base import BaseProvisioner


class LambdaProvisioner(BaseProvisioner):
    """Clones all Lambda functions matching source_env_name to target_env_name."""

    resource_type = ResourceType.LAMBDA_FUNCTION

    def _create(self, env: EnvironmentModel) -> ResourceRecord:
        lam = self.get_target_client("lambda")
        source_lam = self.get_source_client("lambda")

        # Discover source functions
        source_functions = self._list_source_functions(source_lam, env.source_env_name)
        if not source_functions:
            raise SourceResourceNotFoundError(
                f"No Lambda functions found matching source env: {env.source_env_name}",
                resource_type=str(self.resource_type),
            )

        created: list[str] = []
        skipped: list[str] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            for source_name in source_functions:
                target_name = clone_function_name(
                    source_name, env.source_env_name, env.target_env_name
                )

                # Idempotency
                if self._function_exists(lam, target_name):
                    self.logger.warning("Lambda already exists, skipping", extra={"fn": target_name})
                    skipped.append(target_name)
                    continue

                self.logger.info("Cloning Lambda", extra={"source": source_name, "target": target_name})

                # Download source package
                zip_path = Path(tmpdir) / f"{target_name}.zip"
                source_cfg = self._download_package(source_lam, source_name, zip_path)

                # Create new function with source env vars preserved
                self._create_function(lam, source_cfg, target_name, zip_path, env)
                created.append(target_name)

        # Update env vars on ALL cloned functions after Cognito + API GW are known
        all_targets = created + skipped
        for target_name in all_targets:
            self._inject_env_vars(lam, target_name, env)

        return ResourceRecord(
            resource_type=self.resource_type,
            source_id=env.source_env_name,
            target_id=",".join(all_targets),
            target_arn=build_lambda_arn(self.target_region, self.account_id, all_targets[0]) if all_targets else "",
            metadata={"created": created, "skipped": skipped},
        )

    def _list_source_functions(self, lam: object, source_env: str) -> list[str]:
        names: list[str] = []
        paginator = lam.get_paginator("list_functions")  # type: ignore[attr-defined]
        for page in paginator.paginate():
            for fn in page.get("Functions", []):
                if is_base_function(fn["FunctionName"], source_env):
                    names.append(fn["FunctionName"])
        return names

    def _function_exists(self, lam: object, name: str) -> bool:
        try:
            lam.get_function(FunctionName=name)  # type: ignore[attr-defined]
            return True
        except lam.exceptions.ResourceNotFoundException:  # type: ignore[attr-defined]
            return False

    def _download_package(self, lam: object, source_name: str, zip_path: Path) -> dict:
        resp = lam.get_function(FunctionName=source_name)  # type: ignore[attr-defined]
        code_url = resp["Code"]["Location"]
        urllib.request.urlretrieve(code_url, zip_path)
        self.logger.info(
            "Package downloaded",
            extra={"source": source_name, "size_kb": zip_path.stat().st_size // 1024},
        )
        return resp["Configuration"]

    @retry(max_attempts=3, delay_seconds=5.0)
    def _create_function(
        self,
        lam: object,
        source_cfg: dict,
        target_name: str,
        zip_path: Path,
        env: EnvironmentModel,
    ) -> None:
        kwargs: dict = {
            "FunctionName": target_name,
            "Runtime": source_cfg["Runtime"],
            "Handler": source_cfg["Handler"],
            "Role": env.iam_role_arn or source_cfg["Role"],
            "Code": {"ZipFile": zip_path.read_bytes()},
            "Timeout": source_cfg["Timeout"],
            "MemorySize": source_cfg["MemorySize"],
            "Description": f"Cloned for environment: {env.target_env_name}",
        }
        if source_cfg.get("Architectures"):
            kwargs["Architectures"] = source_cfg["Architectures"]
        if source_cfg.get("Layers"):
            kwargs["Layers"] = [layer["Arn"] for layer in source_cfg["Layers"]]
        # Preserve all source environment variables (e.g. CF_SIGNED_URL_PRIVATE_KEY)
        if source_cfg.get("Environment", {}).get("Variables"):
            kwargs["Environment"] = {"Variables": dict(source_cfg["Environment"]["Variables"])}

        lam.create_function(**kwargs)  # type: ignore[attr-defined]

        # Wait for function to become active
        waiter = lam.get_waiter("function_active_v2")  # type: ignore[attr-defined]
        waiter.wait(FunctionName=target_name)
        self.logger.info("Lambda active", extra={"function": target_name})

    @retry(max_attempts=5, delay_seconds=5.0)
    def _inject_env_vars(self, lam: object, target_name: str, env: EnvironmentModel) -> None:
        """Merge source env vars with new environment-specific overrides."""
        try:
            # Wait for any in-flight creation/update to complete before reading or updating config
            waiter = lam.get_waiter("function_updated_v2")  # type: ignore[attr-defined]
            waiter.wait(FunctionName=target_name)
        except Exception:
            pass

        try:
            resp = lam.get_function_configuration(FunctionName=target_name)  # type: ignore[attr-defined]
            base_vars = resp.get("Environment", {}).get("Variables", {})
        except Exception:
            base_vars = {}

        # Resolve the VALID_API_KEY from Secrets Manager (created by SecretsProvisioner)
        valid_api_key = self._get_secret_api_key(env)

        # S3 bucket name is account-scoped — build it from the current account ID
        s3_bucket = f"healthy-aging-buckets-test-{self.account_id}-{self.target_region}-an"

        overrides = {
            "ENV": env.target_env_name,
            "ENV_NAME": env.target_env_name,
            "REGION": self.target_region,
            "USER_POOL_ID": env.user_pool_id,
            "APP_CLIENT_ID": env.app_client_id,
            # Secret name — runtime secret lookup
            "SECRET_NAME": env.secret_name,
            "SECRET_MANAGER_KEY": "HealthyLivingProd/catalyst/KeyJune2025",
            "SECRET_ACCESS_KEY_REGION": "me-central-1",
            "SECRET_KEY": "9f2d4a7c3b1e5f8a6c0d9e743f12b6a8e4c5d7f9a0b3c2d1e6f8a7c9b0d4e3f",
            "DYNAMODB_REGION": env.source_region,
            # API key — must match what Assess frontend sends in x-api-key header
            "VALID_API_KEY": valid_api_key,
            # Cognito / Frontend identifiers
            "NEXT_PUBLIC_USER_POOL_ID": env.user_pool_id,
            "NEXT_PUBLIC_CDN_URL": self.get_media_cdn_url(env),
            # Build S3 bucket name dynamically so it always points to THIS account
            "NEXT_PUBLIC_S3Bucket": s3_bucket,
            "S3_BUCKET": s3_bucket,
            "BUCKET_NAME": s3_bucket,
            "STORAGE_BUCKET": s3_bucket,
            # BHA Scan Step Function
            "SAVE_BHA_RESULT_STATE_MACHINE_ARN": f"arn:aws:states:{self.target_region}:{self.account_id}:stateMachine:save-bha-result",
            "STEP_FUNCTION_REGION": self.target_region,
            # DynamoDB table names (base names, remapped to tenant tables below)
            "CatEncounter_Users_Table": "CatEncounter_Users_Table",
            "TableName": "CatEncounter_Users_Table",
            "NEXT_PUBLIC_Users_Table": "CatEncounter_Users_Table",
            "CatEncounter_Membership_Table": "catEncounter_Membership_Table",
            "CatEncounter_StaffTable": "catEncounter_StaffTable",
            "NEXT_PUBLIC_StaffTable": "catEncounter_StaffTable",
            "Thought_Table": "Thought_Table",
            "Picture_Table": "Picture_Table",
            "CatEncounter_Event_Table": "catEncounter_Event_Table",
            "Event_Landing_Notes": "Event_Landing_Notes",
            "Member_Landing_Notes": "Member_Landing_Notes",
            "Staff_Landing_Notes": "Staff_Landing_Notes",
            "CatEncounter_Dashboard_MessageBoard": "catEncounter_Dashboard_MessageBoard",
            "CheckIn_Table": "CheckIn_Table",
            "StaffCheckIn_Table": "StaffCheckIn_Table",
            "CatEncounter_RecommendedEvent": "CatEncounter_RecommendedEvent",
            "catEncourageStaffAssignments": "catEncourageStaffAssignments",
            "Catalyst_CompConfig": "Catalyst_CompConfig",
            # backendApi reads Engage_CompConfig for org config lookups
            "Engage_CompConfig": "Catalyst_CompConfig",
            # Uppercase env var keys — read by backendApi via process.env.MEMBER_ASSESSMENTS
            "MEMBER_ASSESSMENTS": "memberAssessments",
            "CatalystEngageBHAResults": "CatalystEngageBHAResults",
            # Legacy lowercase key (kept for backward compatibility)
            "memberAssessments": "memberAssessments",
            "memberPlans": "memberPlans",
            "FeelingMeter": "FeelingMeter",
            # Heart Rhythm tables
            "HeartRhythm_User_Table": "HeartRhythm_User_Table",
            "HeartRhythm_Prescriptions_Table": "HeartRhythm_Prescriptions_Table",
            "HeartRhythm_Results_Table": "HeartRhythm_Results_Table",
            "Heart_Rhythm_Transaction_Log": "Heart_Rhythm_Transaction_Log",
            "HeartRhythm_Prescriptions_History_Table": "HeartRhythm_Prescriptions_History_Table",
            "CatalystEngageContactUstable": "CatalystEngageContactUstable",
        }
        # Point every table variable at this tenant's dedicated copy
        # (created by DynamoDBProvisioner); unknown names stay unchanged.
        tables = env.dynamodb_table_names
        overrides = {k: tables.get(v, v) for k, v in overrides.items()}
        merged = merge_env_vars(base_vars, overrides)
        # Also remap table variables inherited from the base Lambda under other names
        # (e.g. catEncounter_StaffTable), so no variable is left pointing at a shared table.
        merged = {k: tables.get(v, v) if isinstance(v, str) else v for k, v in merged.items()}

        lam.update_function_configuration(  # type: ignore[attr-defined]
            FunctionName=target_name,
            Environment={"Variables": merged},
        )
        waiter = lam.get_waiter("function_updated_v2")  # type: ignore[attr-defined]
        waiter.wait(FunctionName=target_name)

    def _get_secret_api_key(self, env: EnvironmentModel) -> str:
        """Read the VALID_API_KEY from the tenant's Secrets Manager secret."""
        try:
            sm = self.get_target_client("secretsmanager")
            resp = sm.get_secret_value(SecretId=env.secret_name)  # type: ignore[attr-defined]
            raw = resp.get("SecretString", "").strip()
            if raw:
                try:
                    import json as _json
                    payload = _json.loads(raw)
                    if isinstance(payload, dict):
                        return payload.get("VALID_API_KEY") or payload.get("api_key") or raw
                except Exception:
                    pass
                return raw
        except Exception as exc:
            self.logger.warning(f"Could not retrieve VALID_API_KEY from secret: {exc}")
        # Fallback: generate a stable key from the secret name so it is consistent
        import hashlib
        return hashlib.sha256(env.secret_name.encode()).hexdigest()[:64]

    def validate(self, record: ResourceRecord) -> bool:
        lam = self.get_target_client("lambda")
        first_fn = (record.target_id or "").split(",")[0]
        if not first_fn:
            return True
        try:
            resp = lam.get_function_configuration(FunctionName=first_fn)
            return resp.get("State") == "Active"
        except Exception:
            return False
