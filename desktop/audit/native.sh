#!/bin/bash
# Native Apple Silicon LEAN audit harness. No account, cloud job or Docker.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$PWD"; w="$root/.tools/lean"
mkdir -p "$w";cd "$w"
export DOTNET_ROOT="$w/sdk" DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 DOTNET_CLI_HOME="$w/home" NUGET_PACKAGES="$w/packages"
if ! test -x "$DOTNET_ROOT/dotnet";then
 curl -fsSL https://dot.net/v1/dotnet-install.sh -o install.sh
 bash install.sh --version 10.0.405 --architecture arm64 --install-dir "$DOTNET_ROOT"
fi
while read -r hash path;do
 mkdir -p "$(dirname "$path")"
 test -f "$path" || curl --retry 3 -fsSL "https://raw.githubusercontent.com/QuantConnect/Lean/78ec670f01303b9c2d6724b06af1033e3ceabbb3/$path" -o "$path"
done < "$root/audit/lean.sha256"
shasum -a 256 -c "$root/audit/lean.sha256"
"$DOTNET_ROOT/dotnet" restore "$root/audit/lean" --locked-mode
"$DOTNET_ROOT/dotnet" build "$root/audit/lean" -c Release --no-restore -o run
py="$root/.tools/dev/runtime/bin/python3.13"
test -x "$py" || bash "$root/scripts/engine.sh"
"$py" -IB "$root/audit/prepare.py"
cd run
mkdir -p results
for scenario in hold ma fee box split;do
 export AUDIT_CASE="$scenario"
 for file in "$scenario".*.csv;do
   if test -f "$file";then mv "$file" "$file.previous";fi
 done
 /usr/bin/sandbox-exec -p '(version 1)(allow default)(deny network*)' "$DOTNET_ROOT/dotnet" NativeAudit.dll > "$scenario.log" 2>&1
 cp results/IndependentAlgorithm.json "$scenario.result.json"
 wc -l "$scenario".fills.csv "$scenario".daily.csv
 tail -1 "$scenario".daily.csv
done
