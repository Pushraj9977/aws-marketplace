"""
test_tenant_isolation.py — Each tenant gets its own DynamoDB tables and its Lambdas point at them.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import boto3
import pytest
from moto import mock_aws

from src.common.constants import TENANT_TABLES, tenant_table_name
from src.common.models import EnvironmentModel
from src.provisioners.dynamodb_provisioner import DynamoDBProvisioner

REGION = "ap-southeast-1"


def _env(name: str) -> EnvironmentModel:
    return EnvironmentModel(
        source_env_name="dev",
        target_env_name=name,
        source_region=REGION,
        target_region=REGION,
        account_id="123456789012",
    )


def _create_base_tables(ddb, names) -> None:
    for name in names:
        ddb.create_table(
            TableName=name,
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
            AttributeDefinitions=[
                {"AttributeName": "pk", "AttributeType": "S"},
                {"AttributeName": "gsi_pk", "AttributeType": "S"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "by-gsi",
                    "KeySchema": [{"AttributeName": "gsi_pk", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            BillingMode="PAY_PER_REQUEST",
        )


def _provisioner() -> DynamoDBProvisioner:
    return DynamoDBProvisioner(
        source_region=REGION,
        target_region=REGION,
        account_id="123456789012",
        state_manager=MagicMock(),
    )


@pytest.fixture
def ddb(aws_credentials):
    with mock_aws():
        yield boto3.client("dynamodb", region_name=REGION)


def test_tenant_table_name():
    assert tenant_table_name("acme", "CatEncounter_Users_Table") == "acme-CatEncounter_Users_Table"


def test_each_tenant_gets_own_tables(ddb):
    _create_base_tables(ddb, TENANT_TABLES)
    prov = _provisioner()
    prov._wait_active = MagicMock()  # moto tables are ACTIVE immediately

    a, b = _env("tenant-a"), _env("tenant-b")
    prov._create(a)
    prov._create(b)

    tables = set(ddb.list_tables()["TableNames"])
    for base in TENANT_TABLES:
        assert a.dynamodb_table_names[base] == f"tenant-a-{base}"
        assert b.dynamodb_table_names[base] == f"tenant-b-{base}"
        assert {f"tenant-a-{base}", f"tenant-b-{base}"} <= tables

    # Schema (incl. GSIs) is copied, data is not
    users = ddb.describe_table(TableName="tenant-a-CatEncounter_Users_Table")["Table"]
    assert users["GlobalSecondaryIndexes"][0]["IndexName"] == "by-gsi"
    assert users["ItemCount"] == 0


def test_missing_base_table_is_skipped_not_mapped(ddb):
    _create_base_tables(ddb, ["CatEncounter_Users_Table"])
    prov = _provisioner()
    prov._wait_active = MagicMock()

    env = _env("tenant-a")
    record = prov._create(env)

    assert env.dynamodb_table_names == {
        "CatEncounter_Users_Table": "tenant-a-CatEncounter_Users_Table"
    }
    assert "Thought_Table" in record.metadata["missing"]


def test_rerun_is_idempotent(ddb):
    _create_base_tables(ddb, ["CatEncounter_Users_Table"])
    prov = _provisioner()
    prov._wait_active = MagicMock()

    prov._create(_env("tenant-a"))
    record = prov._create(_env("tenant-a"))

    assert record.metadata["created"] == []
    assert record.metadata["skipped"] == ["tenant-a-CatEncounter_Users_Table"]


def test_lambda_env_vars_point_at_tenant_tables(monkeypatch):
    from src.provisioners.lambda_provisioner import LambdaProvisioner

    prov = LambdaProvisioner(
        source_region=REGION,
        target_region=REGION,
        account_id="123456789012",
        state_manager=MagicMock(),
    )
    monkeypatch.setattr(prov, "_get_secret_api_key", lambda env: "k")
    monkeypatch.setattr(prov, "get_media_cdn_url", lambda env: "https://cdn")

    env = _env("tenant-a")
    env.dynamodb_table_names = {b: tenant_table_name("tenant-a", b) for b in TENANT_TABLES}

    lam = MagicMock()
    # Base Lambda carries a table variable under a name the override list does not use
    lam.get_function_configuration.return_value = {
        "Environment": {"Variables": {"catEncounter_StaffTable": "catEncounter_StaffTable"}}
    }
    prov._inject_env_vars(lam, "backendApi-tenant-a", env)

    sent = lam.update_function_configuration.call_args.kwargs["Environment"]["Variables"]
    assert sent["CatEncounter_Users_Table"] == "tenant-a-CatEncounter_Users_Table"
    assert sent["MEMBER_ASSESSMENTS"] == "tenant-a-memberAssessments"
    assert sent["Engage_CompConfig"] == "tenant-a-Catalyst_CompConfig"
    assert sent["catEncounter_StaffTable"] == "tenant-a-catEncounter_StaffTable"
    shared = {v for v in sent.values() if v in TENANT_TABLES}
    assert not shared, f"variables still point at shared tables: {shared}"
