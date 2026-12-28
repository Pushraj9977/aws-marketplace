#!/usr/bin/env python3
"""
Update Saas_Landing_Page/regions.js from deployed stack endpoints.

Usage: update_landing_regions.py <region>=<register-url> [...]

Keeps other regions and existing "enabled" flags. New regions start disabled: set
"enabled" to true once a test signup in that region has passed.
"""
import json
import sys
from pathlib import Path

REGIONS_FILE = Path(__file__).resolve().parent.parent / "Saas_Landing_Page" / "regions.js"
PREFIX = "window.CATALYST_REGIONS = "


def update(path: Path, endpoints: dict[str, str]) -> None:
    text = path.read_text()
    header, _, body = text.partition(PREFIX)
    regions = json.loads(body.strip().rstrip(";"))
    by_id = {r["id"]: r for r in regions}
    for region_id, url in endpoints.items():
        if region_id in by_id:
            by_id[region_id]["url"] = url
        else:
            regions.append({"id": region_id, "label": region_id, "enabled": False, "url": url})
    path.write_text(f"{header}{PREFIX}{json.dumps(regions, indent=2)};\n")


if __name__ == "__main__":
    if len(sys.argv) < 2 or not all("=https://" in a for a in sys.argv[1:]):
        sys.exit(__doc__)
    update(REGIONS_FILE, dict(a.split("=", 1) for a in sys.argv[1:]))
    print(f"Updated {REGIONS_FILE}. Upload the landing page for it to take effect.")
