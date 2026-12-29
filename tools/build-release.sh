#!/bin/sh
# Keep the original noninteractive entry point.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
exec sh "$root/build.sh" build "$@"
