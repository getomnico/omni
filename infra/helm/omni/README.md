# Omni Helm chart

This chart deploys one complete Omni install on Kubernetes. It is the equivalent of `docker/docker-compose.yml`: the web app, searcher, indexer, AI service, connector manager and sandbox, plus ParadeDB and Redis.

## Quick start

You need Helm 3.8 or newer and a cluster with a default storage class.

Each Omni release publishes the chart to GitHub Container Registry, with the same version as the images. Install it straight from there:

```bash
helm install omni oci://ghcr.io/getomnico/omni/charts/omni --version <release> \
  --set config.appUrl=http://localhost:3000 \
  --set encryption.key="$(openssl rand -base64 48)" \
  --set encryption.salt="$(openssl rand -hex 16)" \
  --set postgresql.auth.password="$(openssl rand -hex 16)"
```

Replace `<release>` with a version from the [releases page](https://github.com/getomnico/omni/releases), without the leading `v`. The chart's `appVersion` matches, so the images are at the same version.

To install from a checkout of this repository instead:

```bash
helm install omni ./infra/helm/omni \
  --set config.appUrl=http://localhost:3000 \
  --set encryption.key="$(openssl rand -base64 48)" \
  --set encryption.salt="$(openssl rand -hex 16)" \
  --set postgresql.auth.password="$(openssl rand -hex 16)"
```

Wait for the pods to become ready, then open the web UI:

```bash
kubectl port-forward svc/omni-web 3000:3000
```

Go to http://localhost:3000 and sign up. The first account becomes the admin. `config.appUrl` must match the address you use in the browser.

The chart installs without any `--set` flags, but then the encryption key, salt and database password are the public placeholder values from `.env.example`. Set your own before you store real data.

### Keep the encryption key

`encryption.key` and `encryption.salt` encrypt the credentials your connectors store. If you lose them, those credentials can't be read again. Save them somewhere safe, and pass the same values on every `helm upgrade`.

## Using existing Secrets

To keep credentials out of your values files and out of the release, create the Secrets yourself and point the chart at them:

```bash
kubectl create secret generic omni-encryption \
  --from-literal=ENCRYPTION_KEY="$(openssl rand -base64 48)" \
  --from-literal=ENCRYPTION_SALT="$(openssl rand -hex 16)"

kubectl create secret generic omni-db --from-literal=password='...'

helm install omni ./infra/helm/omni \
  --set encryption.existingSecret=omni-encryption \
  --set postgresql.auth.existingSecret=omni-db
```

If you also set `serviceSecrets.existingSecret` (see below), the chart renders no credentials at all.

### If you render the chart with `helm template` or Argo CD

Omni's services use secrets to prove who they are to each other. The chart creates them on install and keeps them on every `helm upgrade`. When you only render the chart, it can't see the ones already in your cluster, so it would make new ones each time. Create them yourself instead, and set `serviceSecrets.existingSecret=omni-service-secrets` and `databaseServiceLogin.enabled=true`:

```bash
key="$(openssl rand -hex 32)"
hash() { printf '%s' "$key:$1" | sha256sum | cut -d ' ' -f 1; }
connector_secrets=()
# List the connectors you use. Two have other names here: google_ads and paperless_ngx.
for id in web google slack; do
  connector_secrets+=("--from-literal=CONNECTOR_SECRET_$id=$id.$(hash "$(hash "$id")")")
done

kubectl create secret generic omni-service-secrets \
  --from-literal=WEB_SERVICE_SECRET="$(openssl rand -hex 32)" \
  --from-literal=AI_SERVICE_SECRET="$(openssl rand -hex 32)" \
  --from-literal=SEARCHER_SERVICE_SECRET="$(openssl rand -hex 32)" \
  --from-literal=CONNECTOR_MANAGER_SERVICE_SECRET="$(openssl rand -hex 32)" \
  --from-literal=DATABASE_SERVICE_PASSWORD="$(openssl rand -hex 32)" \
  --from-literal=CONNECTOR_SECRETS_KEY="$key" \
  "${connector_secrets[@]}"
```

Each connector's secret is computed from `CONNECTOR_SECRETS_KEY`. If you turn on another connector later, read that key from the Secret, compute the new value the same way and add it.

## External Postgres

Turn off the bundled database and describe your server. It must have the ParadeDB extensions (`pg_search` and `pgvector`).

```bash
helm install omni ./infra/helm/omni \
  --set postgresql.enabled=false \
  --set externalDatabase.host=db.example.com \
  --set externalDatabase.ssl=true \
  --set externalDatabase.existingSecret=omni-db \
  --set encryption.existingSecret=omni-encryption
```

The services connect with the login in `omni-db` too. To give them one that can't change the schema or run commands on the database server, set `databaseServiceLogin.enabled=true`. The migrator creates it if your login has `CREATEROLE`. If it doesn't, create the login yourself, and put its password in a Secret that `databaseServiceLogin.existingSecret` names:

```sql
CREATE ROLE omni_service LOGIN PASSWORD '...';
```

For an external Redis, set `redis.enabled=false` and either `externalRedis.url` or `externalRedis.existingSecret` (with `externalRedis.urlKey`).

## Custom images

To run your own build of a service, give its image name under `image.registry`. `imageOverride` takes a full reference instead, which is handy for trying a test build of one service. This example also adds a pod annotation. Change its value to restart the service.

```yaml
web:
  image: my-omni-web # <image.registry>/my-omni-web:<image.tag>
  podAnnotations:
    example.com/restarted-at: "2026-01-01"
ai:
  imageOverride: registry.example.com/omni-ai:test
```

`migrator`, `web`, `searcher`, `indexer`, `ai`, `connectorManager` and `sandbox` accept all three. The migrator image also runs the init containers that wait for the database and the migrations.

## Validation

`values.schema.json` describes every value, so a misspelled or wrongly typed value fails `helm lint`, `helm template` and `helm install`. The `connectors` map accepts any entry name, and each entry has to follow the shared shape described in `values.yaml`.

The `ci/` folder holds value files that CI lints and renders against Kubernetes schemas: external Postgres and Redis with existing Secrets, Ingress, and all optional features. When you add a value, add it to `values.schema.json` and to one of these files.

`ci/custom-images-test.sh` renders the chart and checks that custom image names and pod annotations reach the right containers. It isn't part of CI; run it after changing how images are set. It needs helm.

`ci/install-test.sh` installs the chart on a throwaway kind cluster with the published images at `appVersion`, waits for every pod to be Ready, checks `web` on `/health`, then runs `helm upgrade` and checks that the migrator ran again. It isn't part of CI; run it before changing templates. It needs docker, kind, kubectl and helm.

## How it works

- **Migrations.** The migrator runs as a Job. Each release revision creates a new Job, so `helm upgrade` runs the migrations again. It is a plain Job rather than a Helm hook so that `helm install --wait` works with the bundled database, which doesn't exist yet when a pre-install hook runs. The web, searcher, indexer, AI and connector manager pods have an init container that waits until the database has every migration from their image.
- **Rollbacks.** `helm rollback` to an older revision runs that version's migrator against the newer schema, so the Job may fail. Rolling back across migrations needs a database restore.
- **Sandbox.** The sandbox gets only `PORT`, `SCRATCH_DIR`, `EXECUTION_TIMEOUT` and `SANDBOX_ENABLED`. It runs with a read-only root filesystem, no privilege escalation, and writable volumes at `/tmp` and `/scratch`.
- **Ingress.** The chart doesn't ship a reverse proxy. Enable `ingress` to expose the web service, or use your own.
- **Client addresses.** Rate limits and sign-in records use the client's address. With `ingress.enabled`, web trusts the forwarded header from any private address, which covers an in-cluster ingress controller. If you expose web through your own proxy, set `web.clientIp.trustedProxies`. If your controller sits behind another load balancer, configure the controller to keep the client's address.
- **Image tags.** All images use the chart's `appVersion` unless you set `image.tag`.
- **Connectors.** Each entry in `connectors` becomes a Deployment and Service. Every connector in `docker/docker-compose.yml` has an entry. All of them except web are off by default. See [Connectors, Docling and local embeddings](#connectors-docling-and-local-embeddings).
- **Embedding settings.** Compose sets no AI service variables for local embeddings, and neither does the chart. You choose the embedding provider in the admin UI.

## Connectors, Docling and local embeddings

### Connectors

Turn a connector on with `--set connectors.<name>.enabled=true`:

```bash
helm upgrade --install omni ./infra/helm/omni --reuse-values \
  --set connectors.slack.enabled=true \
  --set connectors.github.enabled=true
```

The chart has an entry for each of these connectors: `google`, `slack`, `atlassian`, `web`, `github`, `notion`, `hubspot`, `google-ads`, `darwinbox`, `fireflies`, `imap`, `nextcloud`, `paperless`, `linear`, `windshift`, `salesforce`, `snowflake`, `zendesk`, `microsoft`, `clickup` and `filesystem`. Ports, limits and settings match Compose.

The google connector gets `OMNI_DOMAIN` from the host of `config.appUrl`. Google webhooks stay off while that host is `localhost`.

The filesystem connector reads files from a volume you mount into its pod. For example, to mount the PVC `my-files` read-only at `/data`:

```yaml
connectors:
  filesystem:
    enabled: true
    volumes:
      - name: files
        persistentVolumeClaim:
          claimName: my-files
    volumeMounts:
      - name: files
        mountPath: /data
        readOnly: true
```

`volumes` and `volumeMounts` work on any connector.

### Docling

Docling converts PDFs and office files to text. Set `docling.enabled=true` to run it in the cluster. The chart then sets `DOCLING_ENABLED` and `DOCLING_URL` on the web app. Switch it on in the admin UI under Document Conversion.

For a GPU, set `docling.image.device=cuda` to use the CUDA image, and add `nvidia.com/gpu: 1` to `docling.resources.limits`.

To use a Docling you run yourself, leave `docling.enabled` off and set `config.doclingEnabled=true` and `config.docling.url`.

### Local embeddings

Set `embeddings.enabled=true` to run HuggingFace text-embeddings-inference. `embeddings.model` picks the model. The default image runs on CPU. For a GPU, set `embeddings.image.tag` to a CUDA tag such as `1.8` and add `nvidia.com/gpu: 1` to `embeddings.resources.limits`. Models are kept on a volume, so a restart doesn't download them again.

Then add an embedding provider of type "Local (TEI)" in the admin UI. Use the API URL from the install notes, like `http://<release>-omni-embeddings:8001/v1`.

## Hardening

Omni's services trust each other and don't authenticate calls between them. Anything that can reach the searcher, indexer, AI service or connector manager can read and change data. If you run Omni next to other workloads, turn on the options below. Both are off by default so a simple install keeps working.

```bash
helm install omni ./infra/helm/omni \
  --set networkPolicy.enabled=true \
  --set podSecurity.restricted=true
```

| Value | What it does |
| --- | --- |
| `networkPolicy.enabled` | Denies all ingress and egress for the release's pods, then allows only the connections in the table below. Needs a network plugin that enforces NetworkPolicy, such as Calico or Cilium. |
| `networkPolicy.ingressNamespaceSelector` | Limits which namespaces can reach `web`, for example your ingress controller's. Empty means any source. |
| `networkPolicy.dns` | Where the cluster DNS runs. Pods may only send DNS queries there. Change it if you use a node-local DNS cache. |
| `networkPolicy.internetEgress.except` | Private, link-local and metadata ranges that pods with internet access can't reach. Remove an entry to allow it, such as a private LLM endpoint. If your pod or Service network uses public addresses, add it here. |
| `networkPolicy.externalEgress.database` / `.redis` | Egress rules for a database or Redis outside the release. Added only to the pods that connect to it. |
| `ai.env.ALLOW_PRIVATE_ADDRESSES` / `connectors.web.env.ALLOW_PRIVATE_ADDRESSES` / `connectors.nextcloud.env.ALLOW_PRIVATE_ADDRESSES` | Set all to `"false"` if the people who are admins in Omni mustn't reach your private network. AI providers, web sources and the Nextcloud servers that users connect to then only use public addresses. This also blocks the bundled embedding server. |
| `podSecurity.restricted` | Runs every pod to the Kubernetes restricted standard: non-root, no privilege escalation, all capabilities dropped, default seccomp profile, and a read-only root filesystem where the image allows it. |
| `podSecurity.runAsUser` | User and group for the Omni images, which don't set one. Default `10001`. |
| `podSecurity.postgresql` / `.redis` | User and `fsGroup` for those images. Default `999`. |

Two things are always on, with no option: the release has one ServiceAccount with no roles, and no pod mounts a Kubernetes API token.

The sandbox is locked down in both modes. It gets no database, Redis or encryption variables, and runs with a read-only root filesystem and no privilege escalation. With `networkPolicy.enabled` it can only receive connections from the AI service and can't open any connection except DNS.

### Network policy rules

The rules follow the `*_URL` settings in `docker/docker-compose.yml`. Every pod can also send DNS queries to the cluster DNS.

| Pod | Accepts connections from | May connect to |
| --- | --- | --- |
| `web` | `networkPolicy.ingressNamespaceSelector`, or anywhere if unset | searcher, indexer, AI, connector manager, docling, Postgres, Redis, public addresses |
| `searcher` | web, AI | AI, Postgres, Redis |
| `indexer` | web | AI, Postgres, Redis |
| `ai` | web, searcher, indexer, connector manager | searcher, connector manager, sandbox, embeddings, docling, Postgres, Redis, public addresses |
| `connector-manager` | web, AI, every connector | every connector, AI, Postgres, Redis, public addresses |
| `<name>-connector` | connector manager | connector manager, Postgres (if `database: true`), Redis (if `redis: true`), public addresses |
| `docling` | web, AI | public addresses, to download models |
| `embeddings` | AI | public addresses, to download models |
| `sandbox` | AI | nothing |
| `migrator` | nothing | Postgres |
| `postgresql` | web, searcher, indexer, AI, connector manager, migrator, connectors with `database: true` | nothing |
| `redis` | web, searcher, indexer, AI, connector manager, connectors with `redis: true` | nothing |

Connectors added under `connectors` are covered automatically. Public addresses means every address outside the `except` list. With an external database or Redis, the rules from `networkPolicy.externalEgress` replace the in-release rule.

Some notes:

- The policies match pod ports, so if you change a service port, the policy follows it.
- If the ingress controller runs on the host network, a namespace selector can't match it. Leave `ingressNamespaceSelector` empty and restrict access at the controller.
- Kubelet health checks aren't blocked by the common network plugins. If yours blocks them, allow the node addresses.

### Pod security exceptions

With `podSecurity.restricted`, all pods run non-root with no added privileges. The root filesystem is read-only for the searcher, indexer, connector manager, connectors, migrator, sandbox and Redis, with an `emptyDir` at `/tmp`. These keep a writable root filesystem:

- `web` and `ai`, which write cache and temporary files outside `/tmp`.
- The AI pod also gets `HOME=/tmp` and an `emptyDir` at `/tmp`, because the non-root user's default home is `/`, which it can't write, and downloaded tokenizers are cached under it.
- `docling` and `embeddings`, which write model caches. Their model volumes are owned through `fsGroup`, and Docling keeps its models under `HOME=/cache` because the non-root user can't enter `/root`.
- `postgresql`, the bundled ParadeDB image, which writes to `/var/run/postgresql` and `/tmp`. It runs as the `postgres` user (999) with its data volume owned through `fsGroup`.

Install into a namespace labeled `pod-security.kubernetes.io/enforce=restricted` to have Kubernetes check this.

## Values

| Key | Default | Description |
| --- | --- | --- |
| `image.registry` | `ghcr.io/getomnico/omni` | Registry and path for the Omni images |
| `image.tag` | `""` | Image tag. Defaults to `appVersion` |
| `image.pullPolicy` | `IfNotPresent` | Image pull policy |
| `imagePullSecrets` | `[]` | Pull secrets for the images |
| `config.appUrl` | `http://localhost:3000` | Public URL of the web UI (`APP_URL`, `ORIGIN`) |
| `config.logLevel` | `info` | `RUST_LOG` for the Rust services and connectors |
| `config.sessionCookieName` | `auth-session` | `SESSION_COOKIE_NAME` |
| `config.sessionDurationDays` | `7` | `SESSION_DURATION_DAYS` |
| `config.aiAnswerEnabled` | `false` | `AI_ANSWER_ENABLED` |
| `config.updateCheckEnabled` | `true` | `UPDATE_CHECK_ENABLED`: tell admins about newer releases |
| `config.doclingEnabled` | `false` | `DOCLING_ENABLED`, for a Docling you run yourself. Always on when `docling.enabled` is true |
| `config.docling.url` | `""` | `DOCLING_URL`. Defaults to the chart's docling Service name |
| `config.semanticSearchTimeoutMs` | `5000` | `SEMANTIC_SEARCH_TIMEOUT_MS` |
| `config.database.maxConnections` | `10` | `DB_MAX_CONNECTIONS` |
| `config.database.acquireTimeoutSeconds` | `3` | `DB_ACQUIRE_TIMEOUT_SECONDS` |
| `config.storage.backend` | `postgres` | `STORAGE_BACKEND`, `postgres` or `s3` |
| `config.storage.s3Bucket` | `""` | `S3_BUCKET`, when the backend is `s3` |
| `config.storage.s3Region` | `""` | `S3_REGION`, when the backend is `s3` |
| `config.otel.endpoint` | `""` | `OTEL_EXPORTER_OTLP_ENDPOINT` |
| `config.otel.deploymentId` | `""` | `OTEL_DEPLOYMENT_ID` |
| `config.otel.deploymentEnvironment` | `production` | `OTEL_DEPLOYMENT_ENVIRONMENT` |
| `config.otel.serviceVersion` | `""` | `SERVICE_VERSION`. Defaults to `appVersion` |
| `encryption.existingSecret` | `""` | Secret holding the encryption key and salt |
| `encryption.keyKey` / `encryption.saltKey` | `ENCRYPTION_KEY` / `ENCRYPTION_SALT` | Keys inside that Secret |
| `encryption.key` / `encryption.salt` | placeholders | Used when no existing Secret is set |
| `postgresql.enabled` | `true` | Run the bundled ParadeDB StatefulSet |
| `postgresql.image.repository` / `.tag` | `paradedb/paradedb` / `0.24.0-pg17` | Bundled database image |
| `postgresql.auth.database` / `.username` | `omni` / `omni` | Bundled database name and user |
| `postgresql.auth.password` | `omni` | Bundled database password |
| `postgresql.auth.existingSecret` / `.passwordKey` | `""` / `password` | Secret and key holding the password |
| `postgresql.args` | Compose settings | Arguments passed to `postgres` |
| `postgresql.shmSize` | `2Gi` | Size of `/dev/shm` |
| `postgresql.persistence.size` / `.storageClass` | `20Gi` / `""` | Data volume |
| `postgresql.resources` | 1 CPU, 3Gi limit | Requests and limits |
| `externalDatabase.host` | `""` | Server host, when `postgresql.enabled` is false |
| `externalDatabase.port` | `5432` | Server port |
| `externalDatabase.database` / `.username` | `omni` / `omni` | Database name and user |
| `externalDatabase.ssl` | `false` | Require TLS |
| `externalDatabase.existingSecret` / `.passwordKey` | `""` / `password` | Secret and key holding the password |
| `externalDatabase.password` | `""` | Password, when no existing Secret is set |
| `databaseServiceLogin.enabled` | on for the bundled Postgres, off with `serviceSecrets.existingSecret` | Give the services their own database login, without admin rights |
| `databaseServiceLogin.username` | `<username>_service` | Name of that login |
| `databaseServiceLogin.existingSecret` / `.passwordKey` | `""` / `password` | Secret and key holding its password |
| `redis.enabled` | `true` | Run the bundled Redis StatefulSet |
| `redis.persistence.enabled` / `.size` | `true` / `1Gi` | Redis data volume |
| `redis.resources` | 0.2 CPU, 256Mi limit | Requests and limits |
| `externalRedis.url` | `""` | `REDIS_URL`, when `redis.enabled` is false |
| `externalRedis.existingSecret` / `.urlKey` | `""` / `REDIS_URL` | Secret and key holding the URL |
| `probes.*` | see `values.yaml` | Startup, readiness and liveness timings for all services |
| `<service>.image` | `omni-<service>` | Image name under `image.registry`, for the core services and the migrator |
| `<service>.imageOverride` | unset | Full image reference. Replaces `image`, `image.registry` and `image.tag` |
| `<service>.podAnnotations` | `{}` | Pod annotations, for the core services and the migrator |
| `migrator.resources` | 0.25 CPU, 256Mi limit | Requests and limits |
| `web.port` | `3000` | Service and container port |
| `web.bodySizeLimit` | `50M` | `BODY_SIZE_LIMIT` |
| `web.clientIp.trustedProxies` | `auto` | Proxies that may report the client's address: IPs, CIDRs, hostnames or `private`. `auto` is `private` with `ingress.enabled`, otherwise none (`TRUSTED_PROXIES`) |
| `web.clientIp.proxyCount` | `1` | Proxies in a row that append to the header (`TRUSTED_PROXY_COUNT`) |
| `web.clientIp.header` | `x-forwarded-for` | Header the proxy sets (`CLIENT_IP_HEADER`) |
| `searcher.port` | `3001` | Service and container port |
| `indexer.port` | `3002` | Service and container port |
| `ai.port` | `3003` | Service and container port |
| `ai.workers` | `2` | `AI_WORKERS` |
| `ai.extractionWorkers` | `1` | `AI_EXTRACTION_WORKERS`, text extraction processes per worker |
| `ai.modelPath` | `/models` | `MODEL_PATH`, where the models volume is mounted |
| `ai.cudaVisibleDevices` | `0` | `CUDA_VISIBLE_DEVICES` |
| `ai.awsRegion` | `""` | `AWS_REGION` |
| `ai.agentMaxIterations` | `50` | `AGENT_MAX_ITERATIONS` |
| `ai.defaultMaxTokens` | `32768` | `DEFAULT_MAX_TOKENS` |
| `ai.approvalTimeoutSeconds` | `600` | `APPROVAL_TIMEOUT_SECONDS` |
| `ai.ocr.*` | see `values.yaml` | OCR of scanned PDFs, and of images if `images` is on, when the AI service extracts document text (`OCR_*`) |
| `ai.persistence.enabled` / `.size` | `true` / `10Gi` | Models volume. Uses an `emptyDir` when disabled |
| `connectorManager.port` | `3004` | Service and container port |
| `connectorManager.*` | see `values.yaml` | Sync, extraction and scheduler limits |
| `sandbox.enabled` | `true` | Deploy the sandbox and point the AI service at it |
| `sandbox.port` | `8090` | Service and container port |
| `sandbox.executionTimeoutSeconds` | `30` | `EXECUTION_TIMEOUT` |
| `sandbox.scratch.persistence.enabled` | `false` | Keep `/scratch` on a volume instead of an `emptyDir` |
| `sandbox.fsGroup` | `1000` | Group that owns the writable volumes |
| `<service>.replicas` | `1` | Replica count for each Deployment |
| `<service>.resources` | Compose limits | Requests and limits for each service |
| `<service>.env` / `.extraEnv` | `{}` / `[]` | Extra environment, as a map or as raw Kubernetes entries |
| `connectors.<name>.enabled` | `true` for `web` only | Deploy the connector |
| `connectors.<name>.port` | `4001` to `4021` | Connector port, as in Compose |
| `connectors.<name>.image` | `omni-<name>-connector` | Image repository under `image.registry` |
| `connectors.<name>.redis` | `false` | Pass `REDIS_URL`. No built-in connector needs it |
| `connectors.<name>.encryption` | `false` | Pass the encryption key and salt. No built-in connector needs them |
| `connectors.<name>.database` | `false` | Pass the database settings. No built-in connector needs them |
| `connectors.<name>.domain` | `true` for `google` | Pass `OMNI_DOMAIN`, the host of `config.appUrl` |
| `connectors.<name>.volumes` / `.volumeMounts` | unset | Raw Kubernetes volumes and mounts for the pod |
| `docling.enabled` | `false` | Deploy Docling |
| `docling.image.device` | `cpu` | `cpu`, or `cuda` for the `-cuda` image |
| `docling.port` | `8003` | Service and container port |
| `docling.maxConcurrentConversions` | `1` | `MAX_CONCURRENT_CONVERSIONS` |
| `docling.persistence.enabled` / `.size` | `true` / `5Gi` | Models volume. Uses an `emptyDir` when disabled |
| `embeddings.enabled` | `false` | Deploy text-embeddings-inference |
| `embeddings.image.repository` / `.tag` | `ghcr.io/huggingface/text-embeddings-inference` / `cpu-1.8` | Image. Use a CUDA tag such as `1.8` for a GPU |
| `embeddings.model` | `BAAI/bge-small-en-v1.5` | Model to serve |
| `embeddings.port` | `8001` | Service and container port |
| `embeddings.extraArgs` | `[]` | Extra arguments for the server |
| `embeddings.persistence.enabled` / `.size` | `true` / `5Gi` | Models volume. Uses an `emptyDir` when disabled |
| `ingress.enabled` | `false` | Create an Ingress for the web service |
| `ingress.className` | `""` | Ingress class |
| `ingress.host` | `""` | Host name |
| `ingress.annotations` | `{}` | Ingress annotations |
| `networkPolicy.*`, `podSecurity.*` | off | See [Hardening](#hardening) |
| `ingress.tls.secretName` | `""` | Existing TLS Secret. Leave empty for plain HTTP |
