"""Terraform upgrades against pretend clouds.

AWS is moto, a fake AWS server. Google Cloud is Terraform's own mock provider. Both really apply
the old release and then the new one, but they start no services, so this only checks what
Terraform changes and that it runs the migrator.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import boto3
import requests

from common import Report, run, wait_for
from releases import AWS_ARCHIVE, GCP_ARCHIVE, Candidate, Release

MOTO_PORT = 15000
MOTO_URL = f"http://127.0.0.1:{MOTO_PORT}"
CONNECTORS = ["web", "google", "slack"]
DOMAIN = "omni.example.com"
OMNI_IMAGE = re.compile(r"ghcr\.io/getomnico/omni/[\w-]+:[\w.-]+")

# A new release may replace these, because they hold no data.
REPLACEABLE = {"aws_ecs_task_definition", "null_resource"}

# Stand in for the cloud command lines, which the configs use to start the migrator.
FAKE_COMMANDS = {
    "aws": 'echo "aws $*" >> "$CLOUD_CALLS"\nfor last in "$@"; do :; done\n'
    'echo \'{"statusCode": 200}\' > "$last"\n',
    "gcloud": 'echo "gcloud $*" >> "$CLOUD_CALLS"\n',
}
MIGRATOR_CALL = re.compile(
    r"^(aws lambda invoke|gcloud run jobs execute) ", re.MULTILINE
)

# moto has no Redis address and can't change a Redis cluster.
MOTO_CACHE = """\
output "endpoint" {
  value = "redis.internal"
}
resource "aws_elasticache_cluster" "redis" {
  lifecycle {
    ignore_changes = all
  }
}
"""
# moto doesn't store these fields, so they would show as changes in every plan.
MOTO_LOST_FIELDS = "[enable_execute_command, availability_zone_rebalancing]"

GCP_TEST = """\
mock_provider "google" {
  mock_data "google_project" {
    defaults = { number = "123456" }
  }
  mock_resource "google_service_account" {
    defaults = {
      email  = "run@upgrade-test.iam.gserviceaccount.com"
      name   = "projects/upgrade-test/serviceAccounts/run@upgrade-test.iam.gserviceaccount.com"
      member = "serviceAccount:run@upgrade-test.iam.gserviceaccount.com"
    }
  }
}
mock_provider "google-beta" {}
variables {
  project_id         = "upgrade-test"
  customer_name      = "upgrade-test"
  github_org         = "getomnico"
  custom_domain      = "omni.example.com"
  enabled_connectors = ["web", "google", "slack"]
}
"""
GCP_RUN = """\
run "%s" {
  state_key = "omni"
  command   = %s
  module {
    source = "./%s"
  }
}
"""
GCP_PROVIDERS = """\
terraform {
  required_providers {
    google      = { source = "hashicorp/google", version = "~> 5.0" }
    google-beta = { source = "hashicorp/google-beta", version = "~> 5.0" }
  }
}
"""


def ignore_changes(resource_type: str, name: str, fields: str) -> str:
    lifecycle = f"  lifecycle {{\n    ignore_changes = {fields}\n  }}\n"
    return f'resource "{resource_type}" "{name}" {{\n{lifecycle}}}\n'


def lost_resources(plan: dict[str, Any]) -> list[str]:
    return [
        change["address"]
        for change in plan["resource_changes"]
        if "delete" in change["change"]["actions"] and change["type"] not in REPLACEABLE
    ]


def changed_resources(plan: dict[str, Any]) -> list[str]:
    return [
        change["address"]
        for change in plan["resource_changes"]
        if set(change["change"]["actions"]) - {"no-op", "read"}
    ]


class Terraform:
    def __init__(self, folder: Path, cache: Path, log: Path):
        self.folder = folder
        self.log = log
        self.calls = folder / "calls.log"
        commands, home, plugins = (
            folder / "bin",
            folder / "home",
            cache / "terraform-plugins",
        )
        for path in (commands, home, plugins):
            path.mkdir(parents=True, exist_ok=True)
        for name, script in FAKE_COMMANDS.items():
            (commands / name).write_text(f"#!/usr/bin/env bash\n{script}")
            (commands / name).chmod(0o755)
        # A home of its own and made-up keys, so that no real cloud account is in reach.
        self.env = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith(("AWS_", "GOOGLE_", "CLOUDSDK_", "TF_"))
        } | {
            "PATH": f"{commands}:{os.environ['PATH']}",
            "HOME": str(home),
            "CLOUD_CALLS": str(self.calls),
            "AWS_ACCESS_KEY_ID": "testing",
            "AWS_SECRET_ACCESS_KEY": "testing",
            "AWS_REGION": "us-east-1",
            "AWS_DEFAULT_REGION": "us-east-1",
            "AWS_ENDPOINT_URL": MOTO_URL,
            "AWS_EC2_METADATA_DISABLED": "true",
            "TF_PLUGIN_CACHE_DIR": str(plugins),
            "TF_IN_AUTOMATION": "1",
        }

    def terraform(self, folder: Path, *args: str) -> str:
        return run(["terraform", *args], cwd=folder, env=self.env, log=self.log)

    def migrator_calls(self) -> int:
        """How often the migrator was started since the last time this was asked."""
        text = self.calls.read_text() if self.calls.exists() else ""
        self.calls.write_text("")
        return len(MIGRATOR_CALL.findall(text))

    def check_images(self, state: str, new: Candidate, report: Report) -> None:
        images = set(OMNI_IMAGE.findall(state))
        old = sorted(image for image in images if not image.endswith(f":{new.version}"))
        report.check(
            f"every service and connector moves to {new.version}",
            bool(images) and not old,
            old,
        )

    def check_aws(self, old: Release, new: Candidate, report: Report) -> None:
        report.section("Terraform on AWS")
        with self.moto() as certificate:
            report.step(f"applying {old.version}")
            old_folder = self.aws_config(old, certificate)
            self.terraform(
                old_folder, "apply", "-auto-approve", "-input=false", "-no-color"
            )
            self.migrator_calls()
            report.step(f"applying {new.version}")
            folder = self.aws_config(new, certificate)
            shutil.copy(old_folder / "terraform.tfstate", folder)
            self.terraform(folder, "plan", "-out=upgrade", "-input=false", "-no-color")
            lost = lost_resources(
                json.loads(self.terraform(folder, "show", "-json", "upgrade"))
            )
            report.check("nothing that holds data is replaced", not lost, lost)
            self.terraform(folder, "apply", "-input=false", "-no-color", "upgrade")
            calls = self.migrator_calls()
            report.check("the migrations run once", calls == 1, f"{calls} runs")
            self.check_images(self.terraform(folder, "show", "-json"), new, report)
            self.terraform(folder, "plan", "-out=again", "-input=false", "-no-color")
            again = json.loads(self.terraform(folder, "show", "-json", "again"))
            changed = changed_resources(again)
            report.check("a second apply would change nothing", not changed, changed)

    def aws_config(self, release: Release, certificate: str) -> Path:
        folder = (
            release.unpack(AWS_ARCHIVE, self.folder / f"aws-{release.version}")
            / "terraform"
        )
        variables = {
            "customer_name": "upgrade-test",
            "github_org": "getomnico",
            "region": "us-east-1",
            "custom_domain": DOMAIN,
            "ssl_certificate_arn": certificate,
            "enabled_connectors": CONNECTORS,
        }
        (folder / "terraform.tfvars.json").write_text(json.dumps(variables))
        modules = folder / "modules"
        (modules / "cache/override.tf").write_text(MOTO_CACHE)
        services = re.findall(
            r'resource "aws_ecs_service" "(\w+)"',
            (modules / "compute/services.tf").read_text(),
        )
        (modules / "compute/override.tf").write_text(
            "".join(
                ignore_changes("aws_ecs_service", s, MOTO_LOST_FIELDS) for s in services
            )
        )
        (modules / "database/override.tf").write_text(
            ignore_changes("aws_ecs_service", "paradedb", "all")
            + ignore_changes("aws_launch_template", "paradedb", "all")
        )
        self.terraform(folder, "init", "-input=false", "-no-color")
        return folder

    @contextmanager
    def moto(self) -> Iterator[str]:
        """Runs the fake AWS server and returns the id of a certificate in it."""
        env = {**self.env, "MOTO_IAM_LOAD_MANAGED_POLICIES": "true"}
        command = [
            sys.executable,
            "-m",
            "moto.server",
            "-H",
            "127.0.0.1",
            "-p",
            str(MOTO_PORT),
        ]
        with (self.folder / "moto.log").open("w") as log:
            server = subprocess.Popen(command, env=env, stdout=log, stderr=log)
        try:

            def up() -> bool:
                try:
                    return requests.get(f"{MOTO_URL}/moto-api/", timeout=2).ok
                except requests.RequestException:
                    return False

            wait_for("the fake AWS server", up, 60)
            yield self.import_certificate()
        finally:
            server.terminate()
            server.wait()

    def import_certificate(self) -> str:
        key, certificate = self.folder / "key.pem", self.folder / "certificate.pem"
        run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365"]
            + ["-keyout", key, "-out", certificate, "-subj", f"/CN={DOMAIN}"]
        )
        acm = boto3.client(
            "acm",
            region_name="us-east-1",
            endpoint_url=MOTO_URL,
            aws_access_key_id="testing",
            aws_secret_access_key="testing",
        )
        return acm.import_certificate(
            Certificate=certificate.read_bytes(), PrivateKey=key.read_bytes()
        )["CertificateArn"]

    def check_gcp(self, old: Release, new: Candidate, report: Report) -> None:
        report.section("Terraform on Google Cloud")
        report.step(f"applying {old.version}, and then {new.version}")
        folder = self.folder / "gcp"
        (folder / "tests").mkdir(parents=True)
        for name, release in (("old", old), ("new", new)):
            config = (
                release.unpack(GCP_ARCHIVE, folder / f"{name}-package") / "terraform"
            )
            # A module that a test runs can't configure its own providers.
            versions = config / "versions.tf"
            versions.write_text(versions.read_text().split('\nprovider "')[0] + "\n")
            config.rename(folder / name)
        (folder / "main.tf").write_text(GCP_PROVIDERS)
        runs = [("old", "apply", "old"), ("plan", "plan", "new")]
        runs += [("upgrade", "apply", "new"), ("again", "plan", "new")]
        test = GCP_TEST + "".join(GCP_RUN % item for item in runs)
        (folder / "tests/upgrade.tftest.hcl").write_text(test)
        self.terraform(folder, "init", "-input=false", "-no-color")
        self.migrator_calls()
        output = self.terraform(folder, "test", "-verbose", "-json")
        results: dict[str, dict[str, Any]] = {}
        for line in output.splitlines():
            message = json.loads(line)
            if message["type"] in ("test_plan", "test_state"):
                results[message["@testrun"]] = message[message["type"]]
        lost = lost_resources(results["plan"])
        report.check("nothing that holds data is replaced", not lost, lost)
        calls = self.migrator_calls()
        report.check(
            "the migrations run once for each release", calls == 2, f"{calls} runs"
        )
        self.check_images(json.dumps(results["upgrade"]), new, report)
        changed = changed_resources(results["again"])
        report.check("a second apply would change nothing", not changed, changed)
