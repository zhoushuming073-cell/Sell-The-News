#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
uv=.tools/uvpkg/bin/uv
base=.tools/cpython/cpython-3.13.18-macos-aarch64-none
if ! test -x "$uv"; then python3 -Im pip install --target .tools/uvpkg uv==0.14.0; fi
test -x "$base/bin/python3.13" || "$uv" python install --install-dir "$PWD/.tools/cpython" --no-bin 3.13.18
if ! test -d .tools/pylibs/duckdb-1.5.6.dist-info; then
 "$uv" pip install --target .tools/pylibs --python "$base/bin/python3.13" duckdb==1.5.6
fi
if ! test -d .tools/pylibs/numpy-2.3.5.dist-info; then
 "$uv" pip install --only-binary :all: --no-deps --target .tools/pylibs --python "$base/bin/python3.13" numpy==2.3.5
fi
r=${1:-.tools/runtime}
mkdir -p "$r/bin" "$r/lib/python3.13/site-packages"
cp "$base/bin/python3.13" "$r/bin/"
rsync -a --exclude 'site-packages' --exclude '__pycache__' --exclude 'test' --exclude 'ensurepip' --exclude 'idlelib' --exclude 'tkinter' --exclude '_tkinter*' "$base/lib/python3.13/" "$r/lib/python3.13/"
rsync -a --exclude '__pycache__' --exclude 'tests/' .tools/pylibs/numpy .tools/pylibs/numpy-2.3.5.dist-info "$r/lib/python3.13/site-packages/"
cp .tools/pylibs/_duckdb*.so "$r/lib/python3.13/site-packages/"
cp -R .tools/pylibs/duckdb-*.dist-info "$r/lib/python3.13/site-packages/"
cp "$base/lib/python3.13/LICENSE.txt" "$r/" 2>/dev/null || true
"$r/bin/python3.13" -IB -c 'import sqlite3,_duckdb,numpy; assert numpy.__version__=="2.3.5"; assert _duckdb.__version__=="1.5.6"; print(_duckdb.sql("select version()").fetchall())'
cp "$base/lib/libpython3.13.dylib" "$r/lib/"
if ! test -d .tools/pylibs/pandas-2.3.3.dist-info; then
 "$uv" pip install --only-binary :all: --no-deps --target .tools/pylibs --python "$base/bin/python3.13" pandas==2.3.3 python-dateutil==2.9.0.post0 pytz==2025.2 tzdata==2025.2 six==1.17.0
fi
rsync -a --exclude '__pycache__' --exclude 'tests/' .tools/pylibs/{pandas*,dateutil,python_dateutil*,six*,pytz*,tzdata*} "$r/lib/python3.13/site-packages/"
"$r/bin/python3.13" -IB -c 'import pandas; assert pandas.__version__=="2.3.3"'
