{{- define "omni.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "omni.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{- define "omni.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/* Labels shared by every object. */}}
{{- define "omni.labels" -}}
helm.sh/chart: {{ include "omni.chart" . }}
app.kubernetes.io/name: {{ include "omni.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/* Selector labels. Call with a dict: root, component. */}}
{{- define "omni.selectorLabels" -}}
app.kubernetes.io/name: {{ include "omni.name" .root }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{/* Full image reference. Call with a dict: root, repository, tag (optional). */}}
{{- define "omni.image" -}}
{{- $tag := default (default .root.Chart.AppVersion .root.Values.image.tag) .tag -}}
{{- printf "%s/%s:%s" .root.Values.image.registry .repository $tag -}}
{{- end }}

{{/*
Image for one of the core services. Call with a dict: root, svc (the service's
values), repository (the default image name). imageOverride is used as given;
otherwise image replaces the name under image.registry.
*/}}
{{- define "omni.serviceImage" -}}
{{- if .svc.imageOverride -}}
{{- .svc.imageOverride -}}
{{- else -}}
{{- include "omni.image" (dict "root" .root "repository" (default .repository .svc.image)) -}}
{{- end -}}
{{- end }}

{{- define "omni.migratorImage" -}}
{{- include "omni.serviceImage" (dict "root" . "svc" .Values.migrator "repository" "omni-migrator") -}}
{{- end }}

{{/* In-cluster Service name for a component. Call with a dict: root, component. */}}
{{- define "omni.svc" -}}
{{- printf "%s-%s" (include "omni.fullname" .root) .component | trunc 63 | trimSuffix "-" -}}
{{- end }}

{{- define "omni.svcUrl" -}}
{{- printf "http://%s:%v" (include "omni.svc" (dict "root" .root "component" .component)) .port -}}
{{- end }}

{{/* Name of the Secret the chart renders from values. */}}
{{- define "omni.secretName" -}}
{{- include "omni.fullname" . -}}
{{- end }}

{{/* ---- Database ---- */}}
{{- define "omni.db.host" -}}
{{- if .Values.postgresql.enabled -}}
{{- include "omni.svc" (dict "root" . "component" "postgresql") -}}
{{- else -}}
{{- required "externalDatabase.host is required when postgresql.enabled is false" .Values.externalDatabase.host -}}
{{- end -}}
{{- end }}

{{- define "omni.db.port" -}}
{{- if .Values.postgresql.enabled -}}5432{{- else -}}{{ .Values.externalDatabase.port }}{{- end -}}
{{- end }}

{{- define "omni.db.name" -}}
{{- if .Values.postgresql.enabled -}}{{ .Values.postgresql.auth.database }}{{- else -}}{{ .Values.externalDatabase.database }}{{- end -}}
{{- end }}

{{- define "omni.db.user" -}}
{{- if .Values.postgresql.enabled -}}{{ .Values.postgresql.auth.username }}{{- else -}}{{ .Values.externalDatabase.username }}{{- end -}}
{{- end }}

{{- define "omni.db.ssl" -}}
{{- if .Values.postgresql.enabled -}}false{{- else -}}{{ .Values.externalDatabase.ssl }}{{- end -}}
{{- end }}

{{- define "omni.db.existingSecret" -}}
{{- if .Values.postgresql.enabled -}}{{ .Values.postgresql.auth.existingSecret }}{{- else -}}{{ .Values.externalDatabase.existingSecret }}{{- end -}}
{{- end }}

{{- define "omni.db.passwordSecretName" -}}
{{- default (include "omni.secretName" .) (include "omni.db.existingSecret" .) -}}
{{- end }}

{{- define "omni.db.passwordSecretKey" -}}
{{- if (include "omni.db.existingSecret" .) -}}
{{- if .Values.postgresql.enabled -}}{{ .Values.postgresql.auth.passwordKey }}{{- else -}}{{ .Values.externalDatabase.passwordKey }}{{- end -}}
{{- else -}}
DATABASE_PASSWORD
{{- end -}}
{{- end }}

{{- define "omni.db.password" -}}
{{- if .Values.postgresql.enabled -}}{{ .Values.postgresql.auth.password }}{{- else -}}{{ .Values.externalDatabase.password }}{{- end -}}
{{- end }}

{{/*
The login that the services use, which can read and write data but isn't the database's admin.
On by default for the bundled database, unless serviceSecrets.existingSecret is set: a Secret made
for an older version has no password for this login. `--reuse-values` leaves databaseServiceLogin
unset on older releases.
*/}}
{{- define "omni.db.serviceLogin.enabled" -}}
{{- $enabled := (.Values.databaseServiceLogin).enabled -}}
{{- if kindIs "bool" $enabled -}}{{ $enabled }}{{- else -}}{{ and .Values.postgresql.enabled (not (.Values.serviceSecrets).existingSecret) }}{{- end -}}
{{- end }}

{{- define "omni.db.serviceUser" -}}
{{- if eq (include "omni.db.serviceLogin.enabled" .) "true" -}}
{{- default (printf "%s_service" (include "omni.db.user" .)) (.Values.databaseServiceLogin).username -}}
{{- else -}}
{{- include "omni.db.user" . -}}
{{- end -}}
{{- end }}

{{- define "omni.db.servicePasswordSecretName" -}}
{{- if eq (include "omni.db.serviceLogin.enabled" .) "true" -}}
{{- default (include "omni.serviceSecrets.secretName" .) (.Values.databaseServiceLogin).existingSecret -}}
{{- else -}}
{{- include "omni.db.passwordSecretName" . -}}
{{- end -}}
{{- end }}

{{- define "omni.db.servicePasswordSecretKey" -}}
{{- if ne (include "omni.db.serviceLogin.enabled" .) "true" -}}
{{- include "omni.db.passwordSecretKey" . -}}
{{- else if (.Values.databaseServiceLogin).existingSecret -}}
{{- .Values.databaseServiceLogin.passwordKey -}}
{{- else -}}
DATABASE_SERVICE_PASSWORD
{{- end -}}
{{- end }}

{{/* Connection settings in the form every Omni service expects. */}}
{{- define "omni.env.db" -}}
- name: DATABASE_USERNAME
  value: {{ include "omni.db.serviceUser" . | quote }}
- name: DATABASE_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ include "omni.db.servicePasswordSecretName" . }}
      key: {{ include "omni.db.servicePasswordSecretKey" . }}
{{ include "omni.env.dbConnection" . }}
{{- end }}

{{/* The same for the migrator, which uses the admin login and creates the services' login. */}}
{{- define "omni.env.dbAdmin" -}}
- name: DATABASE_USERNAME
  value: {{ include "omni.db.user" . | quote }}
- name: DATABASE_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ include "omni.db.passwordSecretName" . }}
      key: {{ include "omni.db.passwordSecretKey" . }}
{{- if eq (include "omni.db.serviceLogin.enabled" .) "true" }}
- name: DATABASE_SERVICE_USERNAME
  value: {{ include "omni.db.serviceUser" . | quote }}
- name: DATABASE_SERVICE_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ include "omni.db.servicePasswordSecretName" . }}
      key: {{ include "omni.db.servicePasswordSecretKey" . }}
{{- end }}
{{ include "omni.env.dbConnection" . }}
{{- end }}

{{- define "omni.env.dbConnection" -}}
- name: DATABASE_HOST
  value: {{ include "omni.db.host" . | quote }}
- name: DATABASE_PORT
  value: {{ include "omni.db.port" . | quote }}
- name: DATABASE_NAME
  value: {{ include "omni.db.name" . | quote }}
- name: DATABASE_SSL
  value: {{ include "omni.db.ssl" . | quote }}
{{- end }}

{{- define "omni.env.dbPool" -}}
- name: DB_MAX_CONNECTIONS
  value: {{ .Values.config.database.maxConnections | quote }}
- name: DB_ACQUIRE_TIMEOUT_SECONDS
  value: {{ .Values.config.database.acquireTimeoutSeconds | quote }}
{{- end }}

{{/* ---- Redis ---- */}}
{{- define "omni.redis.secretName" -}}
{{- default (include "omni.secretName" .) .Values.externalRedis.existingSecret -}}
{{- end }}

{{- define "omni.redis.secretKey" -}}
{{- if .Values.externalRedis.existingSecret -}}{{ .Values.externalRedis.urlKey }}{{- else -}}REDIS_URL{{- end -}}
{{- end }}

{{- define "omni.env.redis" -}}
- name: REDIS_URL
{{- if .Values.redis.enabled }}
  value: {{ printf "redis://%s:6379" (include "omni.svc" (dict "root" . "component" "redis")) | quote }}
{{- else }}
  valueFrom:
    secretKeyRef:
      name: {{ include "omni.redis.secretName" . }}
      key: {{ include "omni.redis.secretKey" . }}
{{- end }}
{{- end }}

{{/* ---- Secrets for calls between services ---- */}}
{{- define "omni.serviceSecrets.secretName" -}}
{{- /* `helm upgrade --reuse-values` leaves serviceSecrets unset on older releases. */ -}}
{{- default (printf "%s-service-secrets" (include "omni.fullname" .)) ((.Values.serviceSecrets).existingSecret) -}}
{{- end }}

{{/* Call with a dict: root, services (list of names such as WEB). */}}
{{- define "omni.env.serviceSecrets" -}}
{{- $name := include "omni.serviceSecrets.secretName" .root -}}
{{- range $i, $service := .services }}
{{- if $i }}
{{ end -}}
- name: {{ $service }}_SERVICE_SECRET
  valueFrom:
    secretKeyRef:
      name: {{ $name }}
      key: {{ $service }}_SERVICE_SECRET
{{- end }}
{{- end }}

{{/* ---- Encryption ---- */}}
{{- define "omni.encryption.secretName" -}}
{{- default (include "omni.secretName" .) .Values.encryption.existingSecret -}}
{{- end }}

{{- define "omni.encryption.keyKey" -}}
{{- if .Values.encryption.existingSecret -}}{{ .Values.encryption.keyKey }}{{- else -}}ENCRYPTION_KEY{{- end -}}
{{- end }}

{{- define "omni.encryption.saltKey" -}}
{{- if .Values.encryption.existingSecret -}}{{ .Values.encryption.saltKey }}{{- else -}}ENCRYPTION_SALT{{- end -}}
{{- end }}

{{- define "omni.env.encryption" -}}
- name: ENCRYPTION_KEY
  valueFrom:
    secretKeyRef:
      name: {{ include "omni.encryption.secretName" . }}
      key: {{ include "omni.encryption.keyKey" . }}
- name: ENCRYPTION_SALT
  valueFrom:
    secretKeyRef:
      name: {{ include "omni.encryption.secretName" . }}
      key: {{ include "omni.encryption.saltKey" . }}
{{- end }}

{{/* ---- OpenTelemetry and storage ---- */}}
{{- define "omni.env.otel" -}}
{{- with .Values.config.otel.endpoint }}
- name: OTEL_EXPORTER_OTLP_ENDPOINT
  value: {{ . | quote }}
{{- end }}
{{- with .Values.config.otel.deploymentId }}
- name: OTEL_DEPLOYMENT_ID
  value: {{ . | quote }}
{{- end }}
- name: OTEL_DEPLOYMENT_ENVIRONMENT
  value: {{ .Values.config.otel.deploymentEnvironment | quote }}
- name: SERVICE_VERSION
  value: {{ default .Chart.AppVersion .Values.config.otel.serviceVersion | quote }}
{{- end }}

{{- define "omni.env.storage" -}}
- name: STORAGE_BACKEND
  value: {{ .Values.config.storage.backend | quote }}
{{- with .Values.config.storage.s3Bucket }}
- name: S3_BUCKET
  value: {{ . | quote }}
{{- end }}
{{- with .Values.config.storage.s3Region }}
- name: S3_REGION
  value: {{ . | quote }}
{{- end }}
{{- end }}

{{/* ---- Service URLs ---- */}}
{{- define "omni.url.searcher" -}}{{ include "omni.svcUrl" (dict "root" . "component" "searcher" "port" .Values.searcher.port) }}{{- end }}
{{- define "omni.url.indexer" -}}{{ include "omni.svcUrl" (dict "root" . "component" "indexer" "port" .Values.indexer.port) }}{{- end }}
{{- define "omni.url.ai" -}}{{ include "omni.svcUrl" (dict "root" . "component" "ai" "port" .Values.ai.port) }}{{- end }}
{{- define "omni.url.connectorManager" -}}{{ include "omni.svcUrl" (dict "root" . "component" "connector-manager" "port" .Values.connectorManager.port) }}{{- end }}
{{- define "omni.url.sandbox" -}}{{ include "omni.svcUrl" (dict "root" . "component" "sandbox" "port" .Values.sandbox.port) }}{{- end }}
{{- define "omni.url.docling" -}}
{{- default (include "omni.svcUrl" (dict "root" . "component" "docling" "port" .Values.docling.port)) .Values.config.docling.url -}}
{{- end }}

{{/* True when Docling is deployed by this chart or enabled against an external URL. */}}
{{- define "omni.docling.enabled" -}}
{{- if or .Values.docling.enabled .Values.config.doclingEnabled -}}true{{- else -}}false{{- end -}}
{{- end }}

{{- define "omni.url.embeddings" -}}
{{- printf "%s/v1" (include "omni.svcUrl" (dict "root" . "component" "embeddings" "port" .Values.embeddings.port)) -}}
{{- end }}

{{/* ---- Pod pieces shared by the services ---- */}}
{{/*
Blocks until the migrator has applied every migration shipped in the image.
The migrator runs as a Job with the rest of the release, so on first install
the services start before the schema exists.
*/}}
{{- define "omni.initContainer.waitForMigrations" -}}
- name: wait-for-migrations
  image: {{ include "omni.migratorImage" . }}
  imagePullPolicy: {{ .Values.image.pullPolicy }}
  command: ["bash", "-c"]
  args:
    - |
      latest=$(ls /migrations | sed -n 's/^\([0-9][0-9]*\)_.*\.sql$/\1/p' | sort -n | tail -n 1)
      latest=$((10#${latest}))
      until applied=$(psql -Atc "SELECT COALESCE(max(version), 0) FROM public._sqlx_migrations WHERE success" 2>/dev/null) \
        && [ "${applied:-0}" -ge "${latest}" ]; do
        echo "waiting for migrations (applied=${applied:-none}, expected=${latest})"
        sleep 3
      done
  env:
    {{- include "omni.env.pg" . | nindent 4 }}
  resources:
    {{- toYaml .Values.migrator.resources | nindent 4 }}
  {{- with include "omni.containerSecurityContext" (dict "root" . "readOnlyRoot" true) }}
  securityContext:
    {{- . | nindent 4 }}
  {{- end }}
{{- end }}

{{/* libpq settings for the psql-based init containers. */}}
{{- define "omni.env.pg" -}}
- name: PGHOST
  value: {{ include "omni.db.host" . | quote }}
- name: PGPORT
  value: {{ include "omni.db.port" . | quote }}
- name: PGUSER
  value: {{ include "omni.db.serviceUser" . | quote }}
- name: PGDATABASE
  value: {{ include "omni.db.name" . | quote }}
- name: PGCONNECT_TIMEOUT
  value: "5"
- name: PGPASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ include "omni.db.servicePasswordSecretName" . }}
      key: {{ include "omni.db.servicePasswordSecretKey" . }}
{{- if eq (include "omni.db.ssl" .) "true" }}
- name: PGSSLMODE
  value: require
{{- end }}
{{- end }}

{{/*
Startup, readiness and liveness probes. Call with a dict: probes, type (http or tcp).
http checks /health; tcp only checks that the port accepts connections.
*/}}
{{- define "omni.probes" -}}
{{- $check := "httpGet:\n  path: /health\n  port: http" -}}
{{- if eq (default "http" .type) "tcp" -}}
{{- $check = "tcpSocket:\n  port: http" -}}
{{- end -}}
startupProbe:
  {{- $check | nindent 2 }}
  periodSeconds: {{ .probes.startup.periodSeconds }}
  failureThreshold: {{ .probes.startup.failureThreshold }}
readinessProbe:
  {{- $check | nindent 2 }}
  periodSeconds: {{ .probes.readiness.periodSeconds }}
  timeoutSeconds: {{ .probes.readiness.timeoutSeconds }}
  failureThreshold: {{ .probes.readiness.failureThreshold }}
livenessProbe:
  {{- $check | nindent 2 }}
  periodSeconds: {{ .probes.liveness.periodSeconds }}
  timeoutSeconds: {{ .probes.liveness.timeoutSeconds }}
  failureThreshold: {{ .probes.liveness.failureThreshold }}
{{- end }}

{{/* User-supplied variables for one service. Call with its values block. */}}
{{- define "omni.env.extra" -}}
{{- range $k, $v := .env }}
- name: {{ $k }}
  value: {{ $v | quote }}
{{- end }}
{{- with .extraEnv }}
{{ toYaml . }}
{{- end }}
{{- end }}

{{/*
Deployment and Service for one component. Call with a dict:
  root, component, svc (the component's values), repository, env (rendered YAML),
  waitForMigrations (bool), volumes, volumeMounts, podSecurityContext,
  securityContext (rendered YAML, optional), readOnlyRoot (bool, used with podSecurity.restricted), runAsUser (optional), strategy (optional), probeType (http or tcp, optional),
  args (rendered YAML list, optional), image (full image reference, optional, replaces the repository),
  tag (optional, overrides the default image tag).
*/}}
{{- define "omni.workload" -}}
{{- $root := .root -}}
{{- $fullname := include "omni.svc" (dict "root" $root "component" .component) -}}
{{- $addTmp := and $root.Values.podSecurity.restricted .readOnlyRoot (not (contains "name: tmp" (default "" .volumes))) -}}
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ $fullname }}
  labels:
    {{- include "omni.labels" $root | nindent 4 }}
    app.kubernetes.io/component: {{ .component }}
spec:
  replicas: {{ .svc.replicas }}
  {{- with .strategy }}
  strategy:
    {{- . | nindent 4 }}
  {{- end }}
  selector:
    matchLabels:
      {{- include "omni.selectorLabels" (dict "root" $root "component" .component) | nindent 6 }}
  template:
    metadata:
      labels:
        {{- include "omni.selectorLabels" (dict "root" $root "component" .component) | nindent 8 }}
      annotations:
        checksum/secret: {{ include (print $root.Template.BasePath "/secret.yaml") $root | sha256sum }}
        {{- with .svc.podAnnotations }}
        {{- toYaml . | nindent 8 }}
        {{- end }}
    spec:
      {{- include "omni.podBase" $root | nindent 6 }}
      enableServiceLinks: false
      {{- with $root.Values.imagePullSecrets }}
      imagePullSecrets:
        {{- toYaml . | nindent 8 }}
      {{- end }}
      {{- with include "omni.podSecurityContext" (dict "root" $root "runAsUser" .runAsUser "extra" .podSecurityContext) }}
      securityContext:
        {{- . | nindent 8 }}
      {{- end }}
      {{- if .waitForMigrations }}
      initContainers:
        {{- include "omni.initContainer.waitForMigrations" $root | nindent 8 }}
      {{- end }}
      containers:
        - name: {{ .component }}
          image: {{ if .image }}{{ .image }}{{ else }}{{ include "omni.image" (dict "root" $root "repository" .repository "tag" .tag) }}{{ end }}
          imagePullPolicy: {{ $root.Values.image.pullPolicy }}
          {{- with .args }}
          args:
            {{- . | nindent 12 }}
          {{- end }}
          ports:
            - name: http
              containerPort: {{ .svc.port }}
          env:
            - name: PORT
              value: {{ .svc.port | quote }}
            {{- .env | nindent 12 }}
          {{- include "omni.probes" (dict "probes" $root.Values.probes "type" .probeType) | nindent 10 }}
          resources:
            {{- toYaml .svc.resources | nindent 12 }}
          {{- with include "omni.containerSecurityContext" (dict "root" $root "readOnlyRoot" .readOnlyRoot "extra" .securityContext) }}
          securityContext:
            {{- . | nindent 12 }}
          {{- end }}
          {{- if or .volumeMounts $addTmp }}
          volumeMounts:
            {{- with .volumeMounts }}
            {{- . | nindent 12 }}
            {{- end }}
            {{- if $addTmp }}
            - name: tmp
              mountPath: /tmp
            {{- end }}
          {{- end }}
      {{- if or .volumes $addTmp }}
      volumes:
        {{- with .volumes }}
        {{- . | nindent 8 }}
        {{- end }}
        {{- if $addTmp }}
        - name: tmp
          emptyDir: {}
        {{- end }}
      {{- end }}
---
apiVersion: v1
kind: Service
metadata:
  name: {{ $fullname }}
  labels:
    {{- include "omni.labels" $root | nindent 4 }}
    app.kubernetes.io/component: {{ .component }}
spec:
  selector:
    {{- include "omni.selectorLabels" (dict "root" $root "component" .component) | nindent 4 }}
  ports:
    - name: http
      port: {{ .svc.port }}
      targetPort: http
{{- end }}

{{/* The id that a connector registers with. */}}
{{- define "omni.connector.id" -}}
{{- get (dict "google-ads" "google_ads" "paperless" "paperless_ngx") . | default . -}}
{{- end }}

{{/* Environment for one connector. Call with a dict: root, component, id, c. */}}
{{- define "omni.connector.env" -}}
{{- $root := .root -}}
{{ include "omni.env.otel" $root }}
- name: RUST_LOG
  value: {{ $root.Values.config.logLevel | quote }}
- name: CONNECTOR_MANAGER_URL
  value: {{ include "omni.url.connectorManager" $root | quote }}
- name: CONNECTOR_HOST_NAME
  value: {{ include "omni.svc" (dict "root" $root "component" .component) | quote }}
- name: CONNECTOR_SECRET
  valueFrom:
    secretKeyRef:
      name: {{ include "omni.serviceSecrets.secretName" $root }}
      key: CONNECTOR_SECRET_{{ .id }}
{{- if .c.redis }}
{{ include "omni.env.redis" $root }}
{{- end }}
{{- if .c.encryption }}
{{ include "omni.env.encryption" $root }}
{{- end }}
{{- if .c.database }}
{{ include "omni.env.db" $root }}
{{ include "omni.env.dbPool" $root }}
{{- end }}
{{- if .c.domain }}
- name: OMNI_DOMAIN
  value: {{ (urlParse $root.Values.config.appUrl).hostname | quote }}
{{- end }}
{{ include "omni.env.extra" .c }}
{{- end }}

{{/* ---- Pod security and service account ---- */}}
{{- define "omni.serviceAccountName" -}}
{{- include "omni.fullname" . -}}
{{- end }}

{{/*
Pod-level settings shared by every pod: the release's ServiceAccount, with no API token.
*/}}
{{- define "omni.podBase" -}}
serviceAccountName: {{ include "omni.serviceAccountName" . }}
automountServiceAccountToken: false
{{- end }}

{{/*
Pod securityContext as YAML, or nothing. Call with a dict: root, runAsUser (optional),
extra (YAML string merged on top, optional). With podSecurity.restricted the pod runs
as a non-root user with the runtime default seccomp profile.
*/}}
{{- define "omni.podSecurityContext" -}}
{{- $sc := dict -}}
{{- if .root.Values.podSecurity.restricted -}}
{{- $uid := int (default .root.Values.podSecurity.runAsUser .runAsUser) -}}
{{- $sc = dict "runAsNonRoot" true "runAsUser" $uid "runAsGroup" $uid "seccompProfile" (dict "type" "RuntimeDefault") -}}
{{- end -}}
{{- if .extra -}}
{{- $sc = merge (fromYaml .extra) $sc -}}
{{- end -}}
{{- if $sc -}}
{{- toYaml $sc -}}
{{- end -}}
{{- end }}

{{/* Makes a models volume writable for the non-root user of a restricted pod. */}}
{{- define "omni.modelsFsGroup" -}}
{{- if .Values.podSecurity.restricted -}}
fsGroup: {{ int .Values.podSecurity.runAsUser }}
{{- end -}}
{{- end }}

{{/*
Container securityContext as YAML, or nothing. Call with a dict: root, readOnlyRoot
(bool, applied only when restricted), extra (YAML string merged on top, optional).
*/}}
{{- define "omni.containerSecurityContext" -}}
{{- $sc := dict -}}
{{- if .root.Values.podSecurity.restricted -}}
{{- $sc = dict "allowPrivilegeEscalation" false "capabilities" (dict "drop" (list "ALL")) "readOnlyRootFilesystem" (default false .readOnlyRoot) -}}
{{- end -}}
{{- if .extra -}}
{{- $sc = merge (fromYaml .extra) $sc -}}
{{- end -}}
{{- if $sc -}}
{{- toYaml $sc -}}
{{- end -}}
{{- end }}
