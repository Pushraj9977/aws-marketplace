"""
marketplace_landing.py — Backend endpoints for the AWS Marketplace SaaS landing flow.
"""
from __future__ import annotations

import hmac
import json
import os
import re
from typing import Any

import boto3

from ..common.logger import get_logger
from . import marketplace_subscriber

logger = get_logger(__name__)


def resolve_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Validate the Marketplace registration token and return the resolved customer."""
    if _http_method(event) == "OPTIONS":
        return _response(200, {"ok": True})

    try:
        token = _extract_marketplace_token(event)
        if not token:
            return _response(400, {"error": "Missing x-amzn-marketplace-token"})

        resolved = _resolve_customer(token)
        return _response(
            200,
            {
                "message": "Marketplace subscription verified",
                "customer": resolved,
            },
        )
    except Exception as exc:
        logger.error("Failed to resolve Marketplace customer: %s", exc)
        return _response(500, {"error": str(exc)})


def register_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Resolve the Marketplace token, normalize the registration payload, and start provisioning."""
    if _http_method(event) == "OPTIONS":
        return _response(200, {"ok": True})

    payload = _extract_payload(event)
    token = _extract_marketplace_token(event, payload)
    if not token:
        return _response(400, {"error": "Missing x-amzn-marketplace-token"})

    company_name = payload.get("company_name") or payload.get("companyName")
    contact_email = payload.get("contact_email") or payload.get("contactEmail")
    if not company_name or not contact_email:
        return _response(
            400,
            {"error": "company_name and contact_email are required"},
        )

    try:
        resolved = _resolve_customer(token)
        subscriber_payload = {
            "reg_token": resolved["customer_identifier"],
            "company_name": company_name,
            "contact_email": contact_email,
            "contact_person": payload.get("contact_person") or payload.get("contactPerson", ""),
            "contact_phone": payload.get("contact_phone") or payload.get("contactPhone", ""),
            "target_region": payload.get("target_region") or payload.get("targetRegion") or payload.get("awsRegion") or "",
        }
        
        from ..common.config import get_config
        from ..common.models import SubscriberModel
        from ..state.subscriber_state_manager import SubscriberStateManager

        config = get_config()
        subscriber = SubscriberModel(**subscriber_payload)
        
        state_mgr = SubscriberStateManager(
            table_name=config.subscribers_table,
            region=config.region,
        )
        state_mgr.put(subscriber)
        logger.info("Marketplace subscriber written to DynamoDB for token %s", resolved["customer_identifier"])

        return _response(200, {
            "message": "Marketplace registration successful, provisioning queued.",
            "reg_token": subscriber.reg_token,
            "marketplace": resolved
        })
    except Exception as exc:
        logger.error("Marketplace registration failed: %s", exc)
        return _response(500, {"error": str(exc)})


def _extract_payload(event: dict[str, Any]) -> dict[str, Any]:
    body = event.get("body", {})
    if isinstance(body, str):
        return json.loads(body or "{}")
    return body or {}


def _extract_marketplace_token(event: dict[str, Any], payload: dict[str, Any] | None = None) -> str:
    payload = payload or _extract_payload(event)
    query = event.get("queryStringParameters") or {}
    return (
        payload.get("marketplace_token")
        or payload.get("x-amzn-marketplace-token")
        or query.get("marketplace_token")
        or query.get("x-amzn-marketplace-token")
        or ""
    )


def _test_run_id(token: str) -> str | None:
    """
    Return the run ID if token is "test-<secret>-<run id>" with this stack's secret.

    Off unless TEST_TOKEN_SECRET holds at least 16 characters.
    """
    secret = os.environ.get("TEST_TOKEN_SECRET", "")
    match = re.fullmatch(r"test-([A-Za-z0-9]+)-([A-Za-z0-9]{1,32})", token)
    if len(secret) < 16 or not match:
        return None
    return match.group(2) if hmac.compare_digest(match.group(1), secret) else None


def _resolve_customer(token: str) -> dict[str, str]:
    # Simulated signup. The run ID, not the secret, is stored as the customer identifier.
    run_id = _test_run_id(token)
    if run_id:
        return {
            "customer_identifier": f"test-{run_id}",
            "product_code": "test-product-code",
            "customer_aws_account_id": "000000000000",
        }
        
    seller_role_arn = os.environ.get("SELLER_ROLE_ARN")
    if seller_role_arn:
        sts = boto3.client("sts")
        assumed = sts.assume_role(
            RoleArn=seller_role_arn,
            RoleSessionName="MarketplaceResolution"
        )
        creds = assumed["Credentials"]
        client = boto3.client(
            "meteringmarketplace",
            aws_access_key_id=creds["AccessKeyId"],
            aws_secret_access_key=creds["SecretAccessKey"],
            aws_session_token=creds["SessionToken"],
        )
    else:
        client = boto3.client("meteringmarketplace")

    response = client.resolve_customer(RegistrationToken=token)
    return {
        "customer_identifier": response.get("CustomerIdentifier", ""),
        "product_code": response.get("ProductCode", ""),
        "customer_aws_account_id": response.get("CustomerAWSAccountId", ""),
    }


def _http_method(event: dict[str, Any]) -> str:
    if "httpMethod" in event:
        return str(event["httpMethod"]).upper()
    request_context = event.get("requestContext", {})
    http = request_context.get("http", {})
    return str(http.get("method", "")).upper()


def _response(status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": _cors_headers(),
        "body": json.dumps(body),
    }


def _cors_headers() -> dict[str, str]:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Content-Type",
        "Access-Control-Allow-Methods": "OPTIONS,POST",
        "Content-Type": "application/json",
    }
