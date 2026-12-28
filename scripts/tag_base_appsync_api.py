#!/usr/bin/env python3
"""Tag the base AppSync API in a region so that AppSyncProvisioner clones the right one."""
import argparse
import sys
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cloning-platform"))
from src.common.base_resources import ENV_TAG, select_base_api  # noqa: E402

BASE_ENV = "dev"


def list_apis(client) -> list[dict]:
    apis, kwargs = [], {"maxResults": 25}
    while True:
        page = client.list_graphql_apis(**kwargs)
        apis.extend(page["graphqlApis"])
        if not page.get("nextToken"):
            return apis
        kwargs["nextToken"] = page["nextToken"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--target", required=True)
    args = parser.parse_args()

    target = boto3.client("appsync", region_name=args.target)
    target_apis = list_apis(target)
    try:
        api = select_base_api(target_apis, BASE_ENV)
        if not api:
            source = boto3.client("appsync", region_name=args.source)
            base = select_base_api(list_apis(source), BASE_ENV)
            matches = [a for a in target_apis if base and a["name"] == base["name"]]
            api = matches[0] if len(matches) == 1 else None
    except ValueError as exc:
        print(f"  [ERROR] {exc}. Correct the '{ENV_TAG}' tags and run again.")
        return 1
    if not api:
        print(f"  [ERROR] Could not identify exactly one base AppSync API in {args.target}.")
        return 1

    if (api.get("tags") or {}).get(ENV_TAG) != BASE_ENV:
        target.tag_resource(resourceArn=api["arn"], tags={ENV_TAG: BASE_ENV})
    print(f"  OK: Base AppSync API in {args.target} is '{api['name']}'.")

    for other in target_apis:
        if other["arn"] != api["arn"] and (other.get("tags") or {}).get(ENV_TAG) == BASE_ENV:
            print(f"  [WARN] '{other['name']}' is also tagged as the base API. Remove that tag.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
