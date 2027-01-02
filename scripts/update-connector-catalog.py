#!/usr/bin/env python3
"""Rewrite services/connector-manager/catalog.json from running connectors.

Start the dev stack with every built-in connector enabled, then run:

    export WEB_SERVICE_SECRET=$(docker exec omni-web cat /run/omni-secrets/WEB_SERVICE_SECRET)
    python3 scripts/update-connector-catalog.py [--url URL] [--add CONNECTOR_ID ...]

The URL defaults to http://localhost:3004. Only connectors already in the
catalog are refreshed, so a local external connector never ships as built-in;
pass --add to bring in a new built-in. Each connector's setup fields come from
its live manifest. Access modes depend on deployment settings such as
GOOGLE_DWD_ENABLED, so an existing entry keeps its own. Sync intervals aren't in manifests, so existing ones
are kept and a new source type gets one hour. Connectors that aren't running
keep their current entry, so a partial stack never drops one.
"""

import argparse
import json
import os
import urllib.request
from pathlib import Path

CATALOG = (
    Path(__file__).resolve().parent.parent / "services/connector-manager/catalog.json"
)
DEFAULT_INTERVAL_SECONDS = 3600
BASE_URL_PLACEHOLDER = "{base_url}"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:3004")
    parser.add_argument("--add", action="append", default=[], metavar="CONNECTOR_ID")
    args = parser.parse_args()
    request = urllib.request.Request(
        f"{args.url}/connectors",
        headers={"Omni-Caller-Secret": os.environ["WEB_SERVICE_SECRET"]},
    )
    with urllib.request.urlopen(request) as response:
        live_entries = json.load(response)

    current = {
        entry["connector_id"]: entry for entry in json.loads(CATALOG.read_text())
    }
    intervals = {
        source_type["slug"]: source_type["default_sync_interval_seconds"]
        for entry in current.values()
        for source_type in entry["source_types"]
    }

    live: dict[str, dict] = {}
    for entry in live_entries:
        manifest = entry["manifest"]
        if manifest["integration_type"] != "connector":
            continue
        connector_id = manifest["connector_id"]
        if connector_id not in current and connector_id not in args.add:
            continue
        aliases = {
            item["source_type"]: item["aliases"]
            for item in manifest["source_type_aliases"]
        }
        connector = {
            "connector_id": manifest["connector_id"],
            "display_name": manifest["display_name"],
            "description": manifest["description"],
            "source_types": [
                {
                    "slug": slug,
                    "aliases": aliases.get(slug, []),
                    "default_sync_interval_seconds": intervals.get(
                        slug, DEFAULT_INTERVAL_SECONDS
                    ),
                }
                for slug in manifest["source_types"]
            ],
        }
        previous = current.get(connector_id, {})
        access_modes = previous.get("access_modes", manifest["access_modes"])
        if access_modes:
            connector["access_modes"] = access_modes
        previous_oauth = previous.get("oauth")
        if previous_oauth and BASE_URL_PLACEHOLDER in json.dumps(previous_oauth):
            # Endpoints built from an address the admin saves (Windshift) stay
            # templated; the live manifest only shows this deployment's address.
            connector["oauth"] = previous_oauth
        elif manifest["oauth"]:
            connector["oauth"] = manifest["oauth"]
        if manifest["user_login"]:
            connector["user_login"] = manifest["user_login"]
        live[connector["connector_id"]] = connector

    merged = {**current, **live}
    missing = sorted(set(current) - set(live))
    CATALOG.write_text(
        json.dumps(
            [merged[key] for key in sorted(merged)], indent=2, ensure_ascii=False
        )
        + "\n"
    )
    print(f"Wrote {len(merged)} connectors to {CATALOG}")
    if missing:
        print(f"Not running, kept as they were: {', '.join(missing)}")


if __name__ == "__main__":
    main()
