"""One-time provenance-preserving extraction. Runtime never imports the research tree."""

import ast
import json
import shutil
import sys
from hashlib import sha256
from pathlib import Path

root = Path(__file__).resolve().parents[2]
out = root / "channels/models"
old = Path(sys.argv[1]).resolve()
seal = old / "results/frozen/v7_1_8"
legacy = seal / "project"
new = old / "results/scoring19"


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


assert (
    digest(seal / "manifest.json")
    == "84e29840a09cade97af5ca528dd6c698ff53444f853f2c235377cc4999123b8b"
)
m = json.loads((seal / "manifest.json").read_text())
r = json.loads((new / "release-1.9.json").read_text())
artifacts = {}
for name in ("v0", "support", "v1_up", "v1_down"):
    source = next(
        legacy.parent / k
        for k, v in m["files"].items()
        if k.startswith("project/") and v == m["frozen"][name]
    )
    assert digest(source) == m["frozen"][name]
    dest = ("shared/" if name in ("v0", "support") else "v18/") + name + ".joblib"
    shutil.copyfile(source, out / dest)
    artifacts[dest] = digest(source)
for file in ("shape/model.joblib", "entry/model.json"):
    assert digest(new / file) == r["weights"][file]
    dest = "v19/" + file.replace("/model", "")
    shutil.copyfile(new / file, out / dest)
    artifacts[dest] = digest(new / file)
    source = old / "scoring19" / Path(file).parent / "model.py"
    assert digest(source) == r["release_code"][str(Path(file).parent / "model.py")]
    body = source.read_text()
    if "shape" in file:
        body = body.replace(
            'Path(__file__).resolve().parents[2] / "results/scoring19/shape/model.joblib"',
            'Path(__file__).with_name("shape.joblib")',
        )
    else:
        body = body.replace("ROOT = HERE.parents[1]\n", "").replace(
            'ROOT / "results/scoring19/entry/model.json"', 'HERE / "entry.json"'
        )
    (out / Path(dest).with_suffix(".py")).write_text(body)
(out / "weights.json").write_text(json.dumps(artifacts, indent=2) + "\n")

# Extract only the reachable function closure. In particular do not include any
# chart labels, paths, offline validation, training or forward observation code.
roots = {"v0_model": ["predict_many"], "channel_support": ["predict"]}
trees = {}
used = {}
modules = (
    "v0_model",
    "v0_edges",
    "v0_preference",
    "v0_joint",
    "v0_sequence",
    "v0_wave",
    "v0_swings",
    "channel_support",
    "channel_presence",
)
for mod in modules:
    path = legacy / (mod + ".py")
    assert digest(path) == m["files"]["project/" + mod + ".py"]
    body = path.read_text().replace(
        "import v0_sequence_extra as seq_extra", "import v0_sequence as seq_extra"
    )
    trees[mod] = ast.parse(body).body
    used[mod] = set()


def include(mod, name):
    if name in used[mod]:
        return
    used[mod].add(name)
    for node in trees[mod]:
        if (
            isinstance(node, ast.FunctionDef)
            and node.name == name
            or isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == name for t in node.targets)
        ):
            for part in ast.walk(node):
                if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load):
                    include(mod, part.id)
                if isinstance(part, ast.Attribute) and isinstance(part.value, ast.Name):
                    for imp in trees[mod]:
                        if isinstance(imp, ast.Import):
                            for a in imp.names:
                                if (
                                    a.asname or a.name
                                ) == part.value.id and a.name in trees:
                                    include(a.name, part.attr)
        if isinstance(node, ast.ImportFrom) and node.module in trees:
            for a in node.names:
                if (a.asname or a.name) == name:
                    include(node.module, a.name)


for mod, names in roots.items():
    for name in names:
        include(mod, name)

for mod, nodes in trees.items():
    names = used[mod]
    if not names:
        continue
    parts = [
        '"""Numerical inference extracted from sealed V7 1.8. See tests/channels/extract.py."""'
    ]
    for node in nodes:
        if (
            isinstance(node, ast.FunctionDef)
            and node.name in names
            or isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id in names for t in node.targets)
        ):
            parts.append(ast.unparse(node))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            node.names = [a for a in node.names if (a.asname or a.name) in names]
            if not node.names:
                continue
            if isinstance(node, ast.ImportFrom):
                if node.module == "v0_data":
                    parts.extend(
                        f"{a.name} = " + str({"WIDTH": 40, "HISTORY": 60}[a.name])
                        for a in node.names
                    )
                    continue
                if node.module in trees:
                    node.level = 1
            if isinstance(node, ast.Import) and node.names[0].name in trees:
                parts.append("from . " + ast.unparse(node))
            else:
                parts.append(ast.unparse(node))
    (out / "shared" / (mod + ".py")).write_text("\n\n".join(parts) + "\n")
