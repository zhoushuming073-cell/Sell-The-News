#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
root="$PWD"; w="$root/.tools/lean"; out="$1"
mkdir -p "$w" "$out/lean" "$out/dotnet"
export DOTNET_ROOT="$w/sdk" DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 DOTNET_CLI_HOME="$w/home" NUGET_PACKAGES="$w/packages"
if ! test -x "$DOTNET_ROOT/dotnet";then
 curl -fsSL https://dot.net/v1/dotnet-install.sh -o "$w/install.sh"
 bash "$w/install.sh" --version 10.0.405 --architecture arm64 --install-dir "$DOTNET_ROOT"
fi
(cd "$w"
while read -r hash path;do
 [[ "$path" = Data/* ]] || continue
 mkdir -p "$(dirname "$path")"
 test -f "$path" || curl --retry 3 -fsSL "https://raw.githubusercontent.com/QuantConnect/Lean/78ec670f01303b9c2d6724b06af1033e3ceabbb3/$path" -o "$path"
 echo "$hash  $path" | shasum -a 256 -c -
done < "$root/audit/lean.sha256")
"$DOTNET_ROOT/dotnet" restore native/ResearchLean.csproj --locked-mode
"$DOTNET_ROOT/dotnet" build native/ResearchLean.csproj -c Release --no-restore -o "$out/lean"
cp native/upstream/{LICENSE,AlgorithmImports.py} native/defaults.json "$out/lean/"
# The NuGet engine lacks optional Research and alternative data plugins.
sed -i '' -e '/^from QuantConnect.Research import/d' -e '/^from QuantConnect.DataSource import/d' "$out/lean/AlgorithmImports.py"
echo '# Sell the News local build removes optional Research and DataSource namespace imports.' >> "$out/lean/AlgorithmImports.py"
cp "$w/Data/market-hours/market-hours-database.json" "$w/Data/symbol-properties/symbol-properties-database.csv" "$out/lean/"
rsync -a --exclude Microsoft.AspNetCore.App "$DOTNET_ROOT"/{dotnet,host,shared,LICENSE.txt,ThirdPartyNotices.txt} "$out/dotnet/"
# Redistribute the license files that accompany the pinned dependency graph.
mkdir -p "$out/lean/licenses"
while read -r name v;do
  pkg="$w/packages/$(printf %s "$name" | tr '[:upper:]' '[:lower:]')/$v"
  [ -d "$pkg" ] || continue
  find "$pkg" -maxdepth 1 -type f \( -iname 'license*' -o -iname 'notice*' -o -iname 'thirdpartynotices*' \) -print | while IFS= read -r path; do
    cp "$path" "$out/lean/licenses/$name-$v-${path##*/}"
  done
done < <(python3 -IB -c 'import json; d=json.load(open("native/packages.lock.json")); [print(k,v["resolved"]) for k,v in d["dependencies"]["net10.0"].items()]')
