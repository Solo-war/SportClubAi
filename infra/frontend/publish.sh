#!/bin/sh
set -eu

staging=$(mktemp -d)
volume_staging=

cleanup() {
    rm -rf "$staging"
    if [ -n "$volume_staging" ]; then
        rm -rf "$volume_staging"
    fi
}
trap cleanup EXIT HUP INT TERM

npm run build -- --outDir "$staging" --emptyOutDir
test -s "$staging/index.html"

volume_staging=$(mktemp -d /frontend-dist/.publish.XXXXXX)
cp -a "$staging"/. "$volume_staging"/

find "$volume_staging" -type f ! -name index.html -exec sh -eu -c '
    stage=$1
    destination=$2
    shift 2
    for file do
        relative=${file#"$stage"/}
        mkdir -p "$destination/$(dirname "$relative")"
        mv -fT "$file" "$destination/$relative"
    done
' sh "$volume_staging" /frontend-dist {} +

mv -fT "$volume_staging/index.html" /frontend-dist/index.html
