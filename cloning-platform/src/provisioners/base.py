"""
base.py — Abstract BaseProvisioner using Template Method pattern.
"""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Any

import boto3

from ..common.constants import ResourceStatus, ResourceType
from ..common.exceptions import ProvisioningError
from ..common.logger import get_logger
from ..common.models import EnvironmentModel, ResourceRecord
from ..state.environment_state_manager import EnvironmentStateManager


class BaseProvisioner(ABC):
    """
    Abstract base class for all AWS resource provisioners.

    Subclasses implement:
        - resource_type  (class attribute)
        - _already_exists(name) -> bool
        - _create(env) -> ResourceRecord
        - validate(record) -> bool

    The public provision() method is the Template Method:
        1. Check if resource already exists (idempotency)
        2. Mark IN_PROGRESS in state
        3. Call _create()
        4. Mark DONE in state
        5. Validate the result
    """

    resource_type: ResourceType  # Must be set by each subclass

    def __init__(
        self,
        source_region: str,
        target_region: str,
        account_id: str,
        state_manager: EnvironmentStateManager,
    ) -> None:
        self.source_region = source_region
        self.target_region = target_region
        self.account_id = account_id
        self.state_manager = state_manager
        self.logger = get_logger(
            self.__class__.__module__,
            resource_type=self.resource_type,
        )

    def get_source_client(self, service: str) -> Any:
        """Return a boto3 client for the given AWS service in the source region."""
        return boto3.client(service, region_name=self.source_region)

    def get_target_client(self, service: str) -> Any:
        """Return a boto3 client for the given AWS service in the target region."""
        return boto3.client(service, region_name=self.target_region)

    def get_client(self, service: str) -> Any:
        """Deprecated: Return a boto3 client for the given AWS service in the target region."""
        return self.get_target_client(service)

    def get_media_cdn_url(self, env: EnvironmentModel) -> str:
        """
        Resolve the regional media CloudFront URL in priority order:
        1. env.cloudfront_url (if explicitly set)
        2. MEDIA_CDN_URL environment variable
        3. SSM Parameter /catalyst/media-cloudfront-url in target_region
        4. Legacy eu-central-1 shared CDN fallback
        """
        if env.cloudfront_url:
            return env.cloudfront_url
        env_cdn = os.environ.get("MEDIA_CDN_URL", "").strip()
        if env_cdn:
            return env_cdn
        try:
            ssm = self.get_target_client("ssm")
            resp = ssm.get_parameter(Name="/catalyst/media-cloudfront-url")
            val = resp.get("Parameter", {}).get("Value", "").strip()
            if val:
                return val
        except Exception:
            pass
        return "https://d34lhh9be61lrg.cloudfront.net"

    def provision(self, env: EnvironmentModel) -> ResourceRecord:
        """
        Template Method — orchestrates the full provisioning flow.

        Args:
            env: Current EnvironmentModel with all context.

        Returns:
            Completed ResourceRecord.

        Raises:
            ProvisioningError: If the create or validate step fails.
        """
        self.logger.info(
            "Starting provisioner",
            extra={"environment_id": env.environment_id, "step": self.resource_type},
        )

        record = ResourceRecord(
            resource_type=self.resource_type,
            source_id=env.source_env_name,
            status=ResourceStatus.IN_PROGRESS,
        )
        self.state_manager.upsert_resource(env.environment_id, record)

        try:
            record = self._create(env)
            self.state_manager.sync_environment(env)
            record.status = ResourceStatus.DONE
            self.state_manager.upsert_resource(env.environment_id, record)
            self.logger.info(
                "Provisioner completed",
                extra={
                    "environment_id": env.environment_id,
                    "target_id": record.target_id,
                    "target_arn": record.target_arn,
                },
            )
        except Exception as exc:
            record.status = ResourceStatus.FAILED
            record.error_message = str(exc)
            self.state_manager.upsert_resource(env.environment_id, record)
            raise ProvisioningError(
                str(exc),
                resource_type=str(self.resource_type),
                resource_id=record.source_id,
            ) from exc

        try:
            is_valid = self.validate(record)
        except Exception as e:
            self.logger.error("Validation threw an exception", extra={"error": str(e), "type": str(type(e))})
            is_valid = False
            
        if not is_valid:
            record.status = ResourceStatus.FAILED
            record.error_message = "Post-create validation failed"
            self.state_manager.upsert_resource(env.environment_id, record)
            raise ProvisioningError(
                f"Validation failed for {self.resource_type}",
                resource_type=str(self.resource_type),
            )

        return record

    @abstractmethod
    def _create(self, env: EnvironmentModel) -> ResourceRecord:
        """Create the AWS resource and return a completed ResourceRecord."""
        ...

    @abstractmethod
    def validate(self, record: ResourceRecord) -> bool:
        """Confirm the created resource is reachable/usable."""
        ...
