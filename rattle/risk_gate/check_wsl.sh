#!/bin/sh
# Check the risk-gate proofs with AnTT, the proof checker of Anthropic's Rattle. Linux only, so on Windows run:
#   wsl -d Ubuntu --exec sh rattle/risk_gate/check_wsl.sh
#
# Needs a built AnTT (about 15 minutes and 9 GB of memory, once):
#   git clone --depth 1 https://github.com/anthropics/rattle ~/src/rattle
#   cd ~/src/rattle/antt && cargo build --release -p antt -p antt-core
# RATTLE_HOME names the clone if it is elsewhere. Exit status 0 means that every theorem was accepted.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
antt_home=${RATTLE_HOME:-$HOME/src/rattle}/antt
antt=$antt_home/target/release/antt
[ -x "$antt" ] || { echo "AnTT is not built: $antt" >&2; exit 2; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/src"
cp "$here"/src/*.antt "$tmp/src/"
ln -s "$antt_home/lib" "$tmp/lib"
cat > "$tmp/antt-project.json" <<'EOF'
{"name": "risk_gate", "mounts": {"std": "lib", "native": "lib/native"}, "native-extensions": ["nat"]}
EOF
cd "$tmp"
# a fresh cache, so the verdict rests on this source alone
ANTT_CACHE_DIR=$tmp/cache nice -n 10 "$antt" check "$@" src
