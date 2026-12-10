#!/usr/bin/env bash
# Checks that custom image names, full image references and pod annotations
# change exactly the containers and pods they should. Needs helm.
#
# Usage: infra/helm/omni/ci/custom-images-test.sh
set -euo pipefail

CHART="$(cd "$(dirname "$0")/.." && pwd)"
REGISTRY=ghcr.io/getomnico/omni
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT

# The filesystem connector has a wait-for-migrations init container too.
render() { helm template omni "$CHART" --set connectors.filesystem.enabled=true "$@"; }

# Fails unless the two renders are identical.
same() {
  diff -u "$1" "$2" || { echo "FAIL: $3" >&2; exit 1; }
  echo "ok: $3"
}

render >"$OUT/default.yaml"

# Custom names: the default render with those three names swapped, plus one
# annotation. Every other image keeps its default.
render --values "$CHART/ci/custom-images.yaml" >"$OUT/custom.yaml"
sed -E "s#(image: $REGISTRY/)omni-(migrator|web|ai):#\1custom-\2:#" "$OUT/default.yaml" >"$OUT/expected.yaml"
grep -v 'example.com/restarted-at' "$OUT/custom.yaml" >"$OUT/custom-no-annotation.yaml"
same "$OUT/expected.yaml" "$OUT/custom-no-annotation.yaml" "custom names replace only the migrator, web and ai images"
if grep -E "image: $REGISTRY/omni-(migrator|web|ai):" "$OUT/custom.yaml"; then
  echo "FAIL: a default image is still used" >&2
  exit 1
fi

# The annotation is on the web pod template and nowhere else.
[ "$(grep -c 'example.com/restarted-at' "$OUT/custom.yaml")" = 1 ]
render --values "$CHART/ci/custom-images.yaml" --show-only templates/web.yaml |
  grep -B2 'example.com/restarted-at' | grep -q 'checksum/secret'
echo "ok: the annotation is only on the web pods"

# Every service accepts all three values.
for entry in migrator:migrator web:web searcher:searcher indexer:indexer ai:ai \
  connectorManager:connector-manager sandbox:sandbox; do
  key="${entry%:*}"
  name="omni-${entry#*:}"
  full="registry.example.com/team/$key:test"

  render --set "$key.image=custom" >"$OUT/custom.yaml"
  sed "s#image: $REGISTRY/$name:#image: $REGISTRY/custom:#" "$OUT/default.yaml" >"$OUT/expected.yaml"
  same "$OUT/expected.yaml" "$OUT/custom.yaml" "$key.image"

  # imageOverride wins over image, image.registry and image.tag.
  render --set "$key.image=custom" --set "$key.imageOverride=$full" >"$OUT/custom.yaml"
  sed -E "s#image: $REGISTRY/$name:.*#image: $full#" "$OUT/default.yaml" >"$OUT/expected.yaml"
  same "$OUT/expected.yaml" "$OUT/custom.yaml" "$key.imageOverride"

  render --set "$key.podAnnotations.test=$key" >"$OUT/custom.yaml"
  [ "$(grep -c "^        test: $key\$" "$OUT/custom.yaml")" = 1 ]
  echo "ok: $key.podAnnotations"
done

for bad in web.image=1 web.imageOverride=true web.podAnnotations=text; do
  if helm lint "$CHART" --set "$bad" >/dev/null 2>&1; then
    echo "FAIL: helm lint accepted $bad" >&2
    exit 1
  fi
  echo "ok: helm lint rejects $bad"
done
