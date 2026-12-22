#!/bin/bash
# Run one ZILLERS crypto -> LEAN cross-check (inside WSL on Windows, natively on macOS/Linux).
#   usage: run_lean.sh <job.json> <data-folder> <results-folder>
# Needs: ~/.dotnet (SDK 10) and a LEAN build at ~/lean (see docs/LEAN_CROSSCHECK.md).
set -euo pipefail
JOB="$1"; DATA="$2"; RESULTS="$3"
export DOTNET_ROOT="$HOME/.dotnet" PATH="$HOME/.dotnet:$PATH" DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 LANG=C.UTF-8 LC_ALL=C.UTF-8
# Without the ICU library (minimal Ubuntu) the dotnet CLI aborts while setting up console encoding.
ldconfig -p 2>/dev/null | grep -q libicu || export DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1
LEAN_BIN="$HOME/lean/Launcher/bin/Release"
SRC="$(cd "$(dirname "$0")/ZillersCryptoLean" && pwd)"
OUT="$HOME/zillers-crypto-lean"
[ -f "$LEAN_BIN/QuantConnect.Lean.Launcher.dll" ] || { echo "LEAN is not built at ~/lean" >&2; exit 3; }
# (Re)build the algorithm when its source is newer than the last build.
if [ ! -f "$OUT/ZillersCryptoLean.dll" ] || [ "$SRC/ZillersCryptoAlgorithm.cs" -nt "$OUT/ZillersCryptoLean.dll" ] || [ "$SRC/ZillersCryptoLean.csproj" -nt "$OUT/ZillersCryptoLean.dll" ]; then
  rm -rf "$HOME/zillers-crypto-lean-src" && mkdir -p "$HOME/zillers-crypto-lean-src" "$OUT"
  cp "$SRC"/ZillersCryptoLean.csproj "$SRC"/ZillersCryptoAlgorithm.cs "$HOME/zillers-crypto-lean-src/"
  dotnet build "$HOME/zillers-crypto-lean-src/ZillersCryptoLean.csproj" -c Release -v quiet -p:LeanBin="$LEAN_BIN" -o "$OUT" >&2
fi
mkdir -p "$RESULTS"
LIMIT=""; command -v timeout >/dev/null 2>&1 && LIMIT="timeout 600"
cd "$LEAN_BIN"
ZILLERS_LEAN_JOB="$JOB" $LIMIT dotnet QuantConnect.Lean.Launcher.dll \
  --algorithm-type-name Zillers.ZillersCryptoAlgorithm --algorithm-language CSharp --algorithm-location "$OUT/ZillersCryptoLean.dll" \
  --data-folder "$DATA/" --results-destination-folder "$RESULTS" --close-automatically true > "$RESULTS/lean.log" 2>&1
grep -E "^.*STATISTICS::" "$RESULTS/lean.log" | sed 's/^.*STATISTICS:: //' || true
