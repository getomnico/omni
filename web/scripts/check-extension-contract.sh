#!/usr/bin/env bash
# Type-checks and builds a scratch copy of web/ with the contract test extension
# installed, so a change to an extension type that breaks extensions fails CI.
#
# `npm run check` still reports errors in core files that are unrelated to
# extensions, so only errors in extension files fail this check.
set -euo pipefail

web_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fixture_dir="$web_dir/tests/fixtures/extensions/contract"
route_group='src/routes/(admin)/admin/settings/(extensions)'

if [ ! -d "$web_dir/node_modules" ]; then
    echo "Run npm ci in $web_dir first" >&2
    exit 1
fi

work_dir="$(mktemp -d)"
if [ -z "${KEEP_SCRATCH:-}" ]; then
    trap 'rm -rf "$work_dir"' EXIT
fi
scratch="$work_dir/web"
mkdir "$scratch"

tar -C "$web_dir" \
    --exclude=./node_modules \
    --exclude=./.svelte-kit \
    --exclude=./build \
    --exclude=./tests/fixtures/extensions \
    -cf - . | tar -C "$scratch" -xf -
ln -s "$web_dir/node_modules" "$scratch/node_modules"

cp -R "$fixture_dir/extension" "$scratch/src/extensions/contract"
cp -R "$fixture_dir/routes/." "$scratch/src/routes/"
cp "$fixture_dir/vite.extensions.ts" "$scratch/vite.extensions.ts"

cd "$scratch"
echo "Scratch copy: $scratch"

echo '::group::npm run check'
set +e
npm run check -- --output machine > check.out 2>&1
check_status=$?
set -e
cat check.out
echo '::endgroup::'

if ! grep -q ' COMPLETED ' check.out; then
    echo "svelte-check did not complete (exit $check_status)" >&2
    exit 1
fi

extension_errors="$(
    grep ' ERROR ' check.out | grep -F \
        -e '"src/extensions/' \
        -e "\"$route_group/" \
        -e '"src/lib/extensions/' \
        -e '"src/lib/server/extensions/' \
        -e '"src/lib/server/users.ts"' \
        -e '"vite.extensions.ts"' \
        -e '"vite.config.ts"' \
        || true
)"
if [ -n "$extension_errors" ]; then
    echo 'Type errors in extension files:' >&2
    echo "$extension_errors" >&2
    exit 1
fi
echo 'No type errors in extension files.'

echo '::group::npm run build'
npm run build
echo '::endgroup::'

expect_in_build() {
    if ! grep -rqF "$1" build; then
        echo "Build output does not contain \"$1\": $2" >&2
        exit 1
    fi
}
expect_in_build 'Contract Extension' 'the extension or its route was not bundled'
expect_in_build 'contract-extension-vite-config-merged' 'vite.extensions.ts was not merged'
expect_in_build '/api/extensions/contract/whoami' 'the server extension was not bundled'

echo 'Extension contract check passed.'
