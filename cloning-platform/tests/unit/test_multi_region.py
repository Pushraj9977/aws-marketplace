"""
test_multi_region.py: Region-specific configuration, base resource selection, and test signups.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from src.common.base_resources import (
    ENV_TAG,
    clone_function_name,
    is_base_function,
    select_base_api,
)
from src.common.config import Config
from src.common.exceptions import ConfigurationError
from src.handlers import marketplace_landing

REPO_ROOT = Path(__file__).resolve().parents[3]
SECRET = "abcdefgh12345678"


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- Amplify app ID ---------------------------------------------------------

def test_amplify_app_id_comes_from_the_stack(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AMPLIFY_APP_ID", "dvirginia")
    assert Config().amplify_app_id == "dvirginia"


def test_frankfurt_app_is_never_used_in_another_region(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.delenv("AMPLIFY_APP_ID")
    with pytest.raises(ConfigurationError):
        _ = Config().amplify_app_id


def test_yaml_app_id_still_works_in_its_own_region(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-central-1")
    monkeypatch.delenv("AMPLIFY_APP_ID")
    assert Config().amplify_app_id == "d246slprgvqfid"


# --- Base resource selection ------------------------------------------------

@pytest.mark.parametrize("name,expected", [
    ("staffApi-dev", True),
    ("staffApi-devon-health", False),
    ("staffApi-acme-dev", False),
    ("device-sync", False),
])
def test_is_base_function(name, expected):
    assert is_base_function(name, "dev") is expected


def test_clone_function_name_replaces_only_the_suffix():
    assert clone_function_name("deviceApi-dev", "dev", "acme") == "deviceApi-acme"


def api(name, tag=None):
    return {"name": name, "apiId": name, "arn": name, "tags": {ENV_TAG: tag} if tag else {}}


def test_base_api_ignores_customer_apis_even_when_mistagged():
    apis = [api("catalyst-api-devon", "dev"), api("catalyst-api-acme"), api("catalysthealthyaging-dev")]
    assert select_base_api(apis, "dev")["name"] == "catalysthealthyaging-dev"
    assert select_base_api(apis[:2], "dev") is None


def test_base_api_prefers_canonical_name_and_rejects_ambiguity():
    two = [api("one", "dev"), api("two", "dev")]
    assert select_base_api([*two, api("catalyst-api-dev", "dev")], "dev")["name"] == "catalyst-api-dev"
    with pytest.raises(ValueError):
        select_base_api(two, "dev")


# --- Test signup tokens -----------------------------------------------------

@pytest.mark.parametrize("secret,token,run_id", [
    (SECRET, f"test-{SECRET}-run1", "run1"),
    (SECRET, "test-wrongwrongwrong1-run1", None),
    (SECRET, "test-anything", None),
    ("disabled", "test-disabled-run1", None),
    ("", "test--run1", None),
])
def test_test_tokens_need_the_stack_secret(monkeypatch, secret, token, run_id):
    monkeypatch.setenv("TEST_TOKEN_SECRET", secret)
    assert marketplace_landing._test_run_id(token) == run_id


def test_secret_is_not_stored_as_customer_identifier(monkeypatch):
    monkeypatch.setenv("TEST_TOKEN_SECRET", SECRET)
    resolved = marketplace_landing._resolve_customer(f"test-{SECRET}-run1")
    assert resolved["customer_identifier"] == "test-run1"


# --- Replication ------------------------------------------------------------

@mock_aws
def test_replication_leaves_customer_rows_behind(aws_credentials):
    rep_mod = load_script("replicate_all_resources")
    rep = rep_mod.FullRegionReplicator("eu-central-1", "us-east-1", {"org-base"})
    for region in ("eu-central-1", "us-east-1"):
        ddb = boto3.client("dynamodb", region_name=region)
        for table in rep_mod.LOOKUP_TABLES + rep_mod.CUSTOMER_TABLES:
            ddb.create_table(
                TableName=table, BillingMode="PAY_PER_REQUEST",
                KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
            )
    src = boto3.client("dynamodb", region_name="eu-central-1")
    dst = boto3.client("dynamodb", region_name="us-east-1")
    for table in ("Thought_Table", "Catalyst_CompConfig"):
        src.put_item(TableName=table, Item={"id": {"S": "customer"}, "organizationId": {"S": "org-acme"}})
        src.put_item(TableName=table, Item={"id": {"S": "base"}, "organizationId": {"S": "org-base"}})
        src.put_item(TableName=table, Item={"id": {"S": "ownerless"}})

    rep.copy_reference_table_data()

    def ids(table):
        return {i["id"]["S"] for i in dst.scan(TableName=table)["Items"]}

    assert ids("Thought_Table") == {"base", "ownerless"}
    assert ids("Catalyst_CompConfig") == {"base"}
    assert rep.failures == []


def test_tenant_tables_are_not_replicated():
    rep_mod = load_script("replicate_all_resources")
    assert rep_mod.is_tenant_table("acme-CatEncounter_Users_Table")
    assert not rep_mod.is_tenant_table("CatEncounter_Users_Table")
    assert not rep_mod.is_tenant_table("MarketplaceSubscribers")


@mock_aws
def test_missing_base_lambdas_are_reported(aws_credentials, monkeypatch):
    rep_mod = load_script("replicate_all_resources")
    monkeypatch.setattr(sys, "argv", ["x", "--target", "us-east-1", "--only", "lambdas"])
    assert rep_mod.main() == 1


# --- Landing page region list -----------------------------------------------

def test_update_landing_regions_keeps_flags_and_disables_new_regions(tmp_path):
    script = load_script("update_landing_regions")
    path = tmp_path / "regions.js"
    path.write_text(script.REGIONS_FILE.read_text())

    script.update(path, {"eu-west-1": "https://new/", "eu-north-1": "https://north/"})

    regions = {r["id"]: r for r in json.loads(re.search(r"\[.*\]", path.read_text(), re.S).group())}
    assert regions["eu-west-1"]["url"] == "https://new/"
    assert regions["eu-west-1"]["enabled"] is True
    assert regions["eu-north-1"]["enabled"] is False
    assert len(regions) == 7
