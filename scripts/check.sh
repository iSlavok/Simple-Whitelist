#!/usr/bin/env bash
# Everything CI does, runnable on a developer machine. GitHub Actions calls this same
# script, so a green run here means the same thing as a green run there.
#
#   scripts/check.sh           build + tests + gametests, plugin, link check   (every push)
#   scripts/check.sh --smoke   the above, then a scripted player on a real server of every
#                              supported version, mod and plugin               (before a release)
set -euo pipefail
cd "$(dirname "$0")/.."

property() { sed -n "s/^$1=//p" gradle.properties; }

echo "== build and test every version"
rm -rf versions/*/build/libs plugin/build/libs   # stale jars must not reach a release
./gradlew build --console=plain
if [ -d plugin ]; then
    echo "== build and test the plugin"
    ./gradlew -p plugin build --console=plain
fi

echo "== every claimed version links"
python3 scripts/verify_compat.py --repo . --expect "$(property minecraft_versions)"

if [ "${1:-}" = "--smoke" ]; then
    echo "== mod on real servers"
    python3 scripts/smoke_server.py --repo .
    if [ -d plugin ]; then
        echo "== plugin on real servers"
        python3 scripts/smoke_server.py --repo . --plugin
    fi
fi
echo "== all checks passed"
