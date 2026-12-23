#!/bin/sh
# Check the risk proofs with AnTT, the proof checker of Anthropic's Rattle: src/Lib.antt is about the risk governor
# and src/RiskBot.antt about RiskBot, which decides the fleet's orders. Linux only, so on Windows run:
#   wsl -d Ubuntu --exec sh rattle/risk_gate/check_wsl.sh
# With --ask it reads a module from standard input instead and prints its `answers` (tests/test_riskbot_proofs.py).
#
# Needs a built AnTT (about 15 minutes and 9 GB of memory, once):
#   git clone --depth 1 https://github.com/anthropics/rattle ~/src/rattle
#   cd ~/src/rattle/antt && cargo build --release -p antt -p antt-core
# RATTLE_HOME names the clone if it is elsewhere. Exit status 0 means that every theorem was accepted, 2 that AnTT is
# not built.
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
cat > "$tmp/antt-project.json" <<'EOP'
{"name": "risk_gate", "mounts": {"std": "lib", "native": "lib/native"}, "native-extensions": ["nat"]}
EOP
cd "$tmp"
# a fresh cache, so the verdict rests on this source alone
export ANTT_CACHE_DIR="$tmp/cache"
if [ "${1:-}" = --ask ]; then
    # a child of RiskBot may use its private names
    mkdir src/RiskBot
    cat > src/RiskBot/Cases.antt
    sed -i '0,/^from Prim/s//mod Cases\n&/' src/RiskBot.antt
    "$antt" check src/RiskBot/Cases.antt >&2 || exit 1
    "$antt" nf --whole src/RiskBot/Cases.antt answers
else
    nice -n 10 "$antt" check "$@" src
fi
