"""A Helm install on a small local Kubernetes cluster, upgraded with `helm upgrade`."""

import json
import os
import secrets
from pathlib import Path
from typing import Any

import yaml

from common import Report, run
from installs import prepare_fixture
from machine import IMAGE_PREFIX, NAME, NETWORK, REGISTRY
from releases import Candidate, Release

CLUSTER = NAME
NODE = f"{CLUSTER}-control-plane"
HOST_PORT, NODE_PORT = 18444, 30080
NAMESPACE, TEST_NAMESPACE = "omni", "test"
WAIT = ("--wait", "--wait-for-jobs", "--timeout", "10m")
REGISTRY_CONFIG = f"""\
server = "http://ghcr.io"
[host."http://{REGISTRY}"]
  capabilities = ["pull", "resolve"]
"""

# A hosted database often gives Omni a login like this one: it owns its database, but it can't
# create roles or extensions.
LIMITED_LOGIN = """
CREATE ROLE omni LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS
    PASSWORD :'password';
ALTER ROLE omni SET statement_timeout = '30s';
CREATE DATABASE omni OWNER omni;
REVOKE ALL ON DATABASE omni FROM PUBLIC;
GRANT CONNECT, TEMPORARY, CREATE ON DATABASE omni TO omni;
\\connect omni
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS fuzzystrmatch;
CREATE EXTENSION IF NOT EXISTS pg_search;
"""


def remove_cluster() -> None:
    if CLUSTER in run(["kind", "get", "clusters"]).split():
        run(["kind", "delete", "cluster", "--name", CLUSTER])


def deployment(
    name: str, container: dict[str, Any], volume: dict[str, Any]
) -> dict[str, Any]:
    labels = {"app": name}
    pod = {"containers": [{"name": name, **container}], "volumes": [volume]}
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name, "namespace": TEST_NAMESPACE},
        "spec": {
            "selector": {"matchLabels": labels},
            "template": {"metadata": {"labels": labels}, "spec": pod},
        },
    }


def service(name: str, namespace: str, **spec: Any) -> dict[str, Any]:
    metadata = {"name": name, "namespace": namespace}
    return {"apiVersion": "v1", "kind": "Service", "metadata": metadata, "spec": spec}


class HelmInstall:
    base = f"http://localhost:{HOST_PORT}"

    def __init__(self, folder: Path, log: Path, *, restricted: bool):
        self.name = "Kubernetes, with helm"
        if restricted:
            self.name += " and restricted pod security"
        self.restricted = restricted
        self.folder = folder
        self.log = log
        self.docs_file = prepare_fixture(folder / "fixture")
        self.env = {**os.environ, "KUBECONFIG": str(folder / "kubeconfig")}

    def kubectl(self, *args: str, stdin: str | None = None) -> str:
        return run(["kubectl", *args], env=self.env, stdin=stdin)

    def helm(self, *args: str | Path) -> None:
        try:
            run(["helm", *args, *WAIT], env=self.env, log=self.log)
        except RuntimeError as error:
            pods = self.kubectl("get", "pods")
            migrator = self.kubectl(
                "logs",
                "-l",
                "app.kubernetes.io/component=migrator",
                "--tail=5",
                "--ignore-errors",
            )
            raise RuntimeError(f"{error}\nMigrator log:\n{migrator}\n{pods}") from error

    def query(self, sql: str) -> str:
        psql = ("psql", "-d", "omni", "-At", "-c", sql)
        if self.restricted:
            command = (
                "-n",
                TEST_NAMESPACE,
                "exec",
                "deploy/database",
                "--",
                *psql,
                "-U",
                "postgres",
            )
        else:
            command = ("exec", "omni-postgresql-0", "--", *psql, "-U", "omni")
        return self.kubectl(*command).strip()

    def start_cluster(self) -> None:
        remove_cluster()
        config = {
            "kind": "Cluster",
            "apiVersion": "kind.x-k8s.io/v1alpha4",
            "containerdConfigPatches": [
                '[plugins."io.containerd.grpc.v1.cri".registry]\n'
                '  config_path = "/etc/containerd/certs.d"\n'
            ],
            "nodes": [
                {
                    "role": "control-plane",
                    "extraMounts": [
                        {
                            "hostPath": str(self.docs_file.parent),
                            "containerPath": "/fixture",
                            "readOnly": True,
                        }
                    ],
                    "extraPortMappings": [
                        {
                            "containerPort": NODE_PORT,
                            "hostPort": HOST_PORT,
                            "listenAddress": "127.0.0.1",
                        }
                    ],
                }
            ],
        }
        command = ["kind", "create", "cluster", "--name", CLUSTER, "--wait", "120s"]
        run(
            [*command, "--config", "-"],
            env=self.env,
            stdin=yaml.safe_dump(config),
            log=self.log,
        )
        run(["docker", "network", "connect", NETWORK, NODE])
        hosts = "/etc/containerd/certs.d/ghcr.io/hosts.toml"
        write = f"mkdir -p $(dirname {hosts}) && cat > {hosts}"
        run(["docker", "exec", "-i", NODE, "sh", "-c", write], stdin=REGISTRY_CONFIG)
        for namespace in (NAMESPACE, TEST_NAMESPACE):
            self.kubectl("create", "namespace", namespace)
        self.kubectl("config", "set-context", "--current", f"--namespace={NAMESPACE}")
        if self.restricted:
            # Kubernetes then refuses any pod that doesn't meet the restricted standard.
            enforce = "pod-security.kubernetes.io/enforce=restricted"
            self.kubectl("label", "namespace", NAMESPACE, enforce)

    def install(self, old: Release) -> None:
        self.start_cluster()
        password = secrets.token_hex(12)
        values: dict[str, Any] = {
            "config": {"appUrl": self.base, "sessionDurationDays": 5},
            "encryption": {"key": secrets.token_hex(32), "salt": secrets.token_hex(16)},
        }
        defaults = yaml.safe_load(run(["helm", "show", "values", old.chart]))
        if self.restricted:
            image = defaults["postgresql"]["image"]
            self.start_database(f"{image['repository']}:{image['tag']}", password)
            values["podSecurity"] = {"restricted": True}
            values["postgresql"] = {"enabled": False}
            host = f"database.{TEST_NAMESPACE}"
            values["externalDatabase"] = {"host": host, "password": password}
        else:
            values["postgresql"] = {"auth": {"password": password}}
        if "agentsEnabled" in defaults["config"]:
            values["config"]["agentsEnabled"] = True
        values_file = self.folder / "values.yaml"
        values_file.write_text(yaml.safe_dump(values))
        self.helm("install", "omni", old.chart, "-f", values_file)
        secret = (
            "exec",
            "deploy/omni-connector-manager",
            "--",
            "omni-connector-manager",
        )
        self.start_fixture(
            self.kubectl(*secret, "connector-secret", "testdocs").split()[-1]
        )

    def start(self, name: str, *objects: dict[str, Any]) -> None:
        self.kubectl("apply", "-f", "-", stdin=yaml.safe_dump_all(objects))
        wait = ("rollout", "status", f"deploy/{name}", "--timeout=180s")
        self.kubectl("-n", TEST_NAMESPACE, *wait)

    def start_database(self, image: str, password: str) -> None:
        container = {
            "image": image,
            "env": [{"name": "POSTGRES_PASSWORD", "value": secrets.token_hex(12)}],
            "volumeMounts": [{"name": "shared-memory", "mountPath": "/dev/shm"}],
            "readinessProbe": {"exec": {"command": ["pg_isready", "-h", "127.0.0.1"]}},
        }
        volume = {
            "name": "shared-memory",
            "emptyDir": {"medium": "Memory", "sizeLimit": "1Gi"},
        }
        self.start(
            "database",
            deployment("database", container, volume),
            service(
                "database",
                TEST_NAMESPACE,
                selector={"app": "database"},
                ports=[{"port": 5432}],
            ),
        )
        psql = (
            "psql",
            "-U",
            "postgres",
            "-v",
            "ON_ERROR_STOP=1",
            "-v",
            f"password={password}",
        )
        command = ("-n", TEST_NAMESPACE, "exec", "-i", "deploy/database", "--", *psql)
        self.kubectl(*command, stdin=LIMITED_LOGIN)

    def start_fixture(self, connector_secret: str) -> None:
        # It has a namespace of its own, because the restricted standard forbids host folders.
        manager = f"http://omni-connector-manager.{NAMESPACE}:3004"
        container = {
            "image": "python:3.12-alpine",
            "command": ["python", "-u", "/fixture/fixture.py"],
            "env": [
                {"name": "CONNECTOR_MANAGER_URL", "value": manager},
                {"name": "CONNECTOR_SECRET", "value": connector_secret},
            ],
            "volumeMounts": [
                {"name": "fixture", "mountPath": "/fixture", "readOnly": True}
            ],
        }
        volume = {"name": "fixture", "hostPath": {"path": "/fixture"}}
        ports = [{"name": f"p{port}", "port": port} for port in (8000, 8001, 8002)]
        real_name = f"fixture.{TEST_NAMESPACE}.svc.cluster.local"
        web = {
            "app.kubernetes.io/instance": "omni",
            "app.kubernetes.io/component": "web",
        }
        web_ports = [{"port": 3000, "nodePort": NODE_PORT}]
        self.start(
            "fixture",
            deployment("fixture", container, volume),
            service(
                "fixture", TEST_NAMESPACE, selector={"app": "fixture"}, ports=ports
            ),
            service("fixture", NAMESPACE, type="ExternalName", externalName=real_name),
            service(
                "web-from-outside",
                NAMESPACE,
                type="NodePort",
                selector=web,
                ports=web_ports,
            ),
        )

    def upgrade(self, new: Candidate) -> None:
        self.helm("upgrade", "omni", new.chart, "--reset-then-reuse-values")

    def check_services(self, new: Candidate, report: Report) -> None:
        pods = json.loads(self.kubectl("get", "pods", "-o", "json"))["items"]
        old_images, restarted = [], []
        for pod in pods:
            if (
                pod["status"]["phase"] == "Succeeded"
                or "deletionTimestamp" in pod["metadata"]
            ):
                continue
            for status in pod["status"]["containerStatuses"]:
                name = f"{pod['metadata']['name']} {status['image']}"
                if status["restartCount"]:
                    restarted.append(f"{name} restarted {status['restartCount']} times")
                if IMAGE_PREFIX in status["image"] and not name.endswith(
                    f":{new.version}"
                ):
                    old_images.append(name)
        # Helm waits until every pod is ready, and fails if one isn't.
        report.check("every service is healthy", True)
        report.check(f"every service runs {new.version}", not old_images, old_images)
        report.check("no service crashed on the way", not restarted, restarted)
