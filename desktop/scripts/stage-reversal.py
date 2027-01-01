"""Import this Mac's V7 history and a verified, immutable pair in a new workspace.

Never attaches to a running client. With no --publish, all work is disposable.
Old evidence is kept separately; a new workspace starts with zero training votes.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from channels import desk, index, reviews, snapshots
from channels.migrate import migrate


def require(condition, detail):
    if not condition:
        raise RuntimeError(str(detail))


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def quiet():
    for name in ("sell-the-news", "V7HumanLabelingClient", "V7ChannelReview19"):
        check = subprocess.run(["pgrep", "-x", name], capture_output=True, check=False)
        require(check.returncode == 1, f"{name} 仍在运行或尚未确认退出")


def stage(data, pair, audit, notes, publish):
    os.umask(0o077)
    destination = data / "Reversal/v7"
    if publish:
        quiet()
        require(not os.path.lexists(destination), "保留现有反转工作区，禁止覆盖")
        destination.parent.mkdir(exist_ok=True, mode=0o700)
    source = index.source_path(data)
    rev, pipeline = index.revision(source), snapshots.pipeline()
    with TemporaryDirectory(
        dir=destination.parent if publish else HERE / ".tools"
    ) as temp:
        root = Path(temp) / "v7"
        root.mkdir(mode=0o700)
        provenance = {}
        for pool, file in desk.POOLS.items():
            old, new = pair / file, root / file
            require(old.is_file() and not old.is_symlink(), old)
            for suffix in ("-wal", "-journal"):
                require(not Path(str(old) + suffix).exists(), "输入库仍在写入")
            meta = snapshots.metadata(old)
            require(
                meta["inputRevision"] == rev and meta["pipeline"] == pipeline,
                "冻结文件与安装环境不一致",
            )
            require(
                meta["source"] == str(source.resolve())
                and meta["market"] == (pool == "market"),
                file,
            )
            subprocess.run(["/bin/cp", "-c", str(old), str(new)], check=True)
            new.chmod(0o600)
            with closing(desk.connect(root, pool)) as db:
                require(db.execute("PRAGMA quick_check").fetchall()[0][0] == "ok", file)
                low, high, n, rows = db.execute(
                    "select min(day),max(day),count(*),sum(scanned) from sessions"
                ).fetchone()
                require(n > 0 and rows == meta["lab_catalog"]["rows"], pool)
                require(
                    low == meta["lab_catalog"]["start"]
                    and high == meta["lab_catalog"]["end"],
                    pool,
                )
            digest = sha(new)
            require(sha(old) == digest, file)
            provenance[pool] = {
                "file": file,
                "first": low,
                "last": high,
                "days": n,
                "rows": rows,
                "sha256": digest,
            }
            print(json.dumps(provenance[pool]), file=sys.stderr, flush=True)
        require(
            provenance["market"]["last"] == provenance["fixed"]["last"],
            "两库交易日不同",
        )
        batch = migrate(root, data, audit=audit, notes=notes)
        require(
            not batch["missing"] and not batch["conflicts"],
            (batch["missing"], batch["conflicts"]),
        )
        for entry in batch["archives"].values():
            for file, digest in entry["files"].items():
                require(sha(root / "imports" / entry["id"] / file) == digest, file)
        replay = migrate(root, data, audit=audit, notes=notes)
        require(
            replay["added"] == 0 and replay["manifest"] == batch["manifest"],
            "导入不幂等",
        )
        with closing(reviews.open_db(root)) as db:
            center = reviews.center(db)
            require(
                center["state"]["total"] == 0 and not center["versions"],
                "意外的学习记录",
            )
            require(
                db.execute("select count(*) from revisions").fetchone()[0] == 0,
                "测试标签残留",
            )
            require(
                db.execute("pragma integrity_check").fetchone()[0] == "ok",
                "复盘库校验失败",
            )
            require(
                db.execute("pragma wal_checkpoint(truncate)").fetchone()[0] == 0,
                "账本正在写入",
            )
        manifest = Path(batch["manifest"])
        require(manifest.stem == sha(manifest), "来源清单已变动")
        require(
            index.revision(source) == rev and pipeline == snapshots.pipeline(),
            "导入期间行情或模型已更新",
        )
        result = {
            "published": publish,
            "catalogs": provenance,
            "inputRevision": rev,
            "pipeline": pipeline,
            "archives": len(batch["archives"]),
            "manifest": str(manifest.relative_to(root)),
            **{
                k: batch[k]
                for k in (
                    "added",
                    "duplicates",
                    "seen",
                    "counts",
                    "missing",
                    "conflicts",
                )
            },
        }
        if publish:
            quiet()
            require(not os.path.lexists(destination), "目标目录刚建好，保留已有内容")
            root.rename(destination)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("data", "pair", "audit", "notes"):
        parser.add_argument(key, type=lambda x: Path(x).resolve(strict=True))
    parser.add_argument(
        "--publish", action="store_true", help="在尚未创建 v7 目录时发布新工作区"
    )
    print(json.dumps(stage(**vars(parser.parse_args())), ensure_ascii=False, indent=2))
