#!/usr/bin/env bash
# Build redistributable files only from the assembled source and installer.
set -Eeuo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
src=$(cd -- "$1" && pwd)
mkdir -p -- "$2"
out=$(cd -- "$2" && pwd)
pkg="$out/ydisks-linux-amd64"
mkdir -p "$pkg/selection/goofish_cli/core" "$pkg/units"
cd "$src"
export GOOS=linux GOARCH=amd64 CGO_ENABLED=0
go build -trimpath -buildvcs=false -ldflags='-s -w -X xianyu-go/internal/version.Version=1.1.0+item-copy.98' -o "$pkg/xianyu-server" ./cmd/server
go build -trimpath -buildvcs=false -ldflags='-s -w' -o "$pkg/selection/selection-read" ./cmd/selection-read
cp LICENSE NOTICE "$pkg/"
cp "$here/install.sh" "$here/安装说明.md" "$pkg/"
for name in service.py market.py sitewide.py sample_board.py resource_match.py cli_read.py discovery.py heat_history.py directions.py trials.py today.py explore.py opportunity.py; do
  cp "packaging/selection/$name" "$pkg/selection/"
done
cp packaging/selection/goofish_cli/{LICENSE,NOTICE} "$pkg/selection/goofish_cli/"
cp packaging/selection/goofish_cli/core/{errors,item_data,search_data}.py "$pkg/selection/goofish_cli/core/"
cp packaging/selection/ydisks-selection{.service,-browser.socket,-browser@.service} "$pkg/units/"
(cd "$pkg" && find . -type f ! -name CONTENTS.sha256 -print0 | sort -z | xargs -0 sha256sum > CONTENTS.sha256)
cd "$out"
tar -czf ydisks-linux-amd64.tar.gz ydisks-linux-amd64
sha256sum ydisks-linux-amd64.tar.gz > SHA256SUMS
