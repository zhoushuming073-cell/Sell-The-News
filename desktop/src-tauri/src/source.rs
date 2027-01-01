use duckdb::{params_from_iter, Connection, Row};
use serde::Serialize;
use std::{
    fs,
    os::unix::fs::MetadataExt,
    path::{Path, PathBuf},
};

pub type Result<T> = std::result::Result<T, String>;
pub const BUSY: &str = "数据更新中，请稍后刷新重试";
const SCHEMA: &str = "无法读取已发布的日K。请检查分区、必需列、类型及访问权限";
const MODES: [&str; 3] = ["raw", "split", "all"];
#[derive(Clone, Debug, PartialEq)]
struct Part {
    path: String,
    inode: u64,
    size: u64,
    modified: (i64, i64),
}
#[derive(Clone, Debug, PartialEq)]
pub struct Dataset {
    pub mode: String,
    files: Vec<Part>,
}
#[derive(Clone, Debug, PartialEq)]
pub struct Source {
    pub root: PathBuf,
    pub sets: Vec<Dataset>,
}
#[derive(Serialize)]
pub struct Coverage {
    pub mode: String,
    pub first: String,
    pub last: String,
    pub rows: i64,
    pub feed: String,
}
#[derive(Serialize)]
pub struct Catalog {
    pub path: String,
    pub modes: Vec<Coverage>,
    pub symbols: Vec<String>,
    pub latest: String,
}

fn regular(p: &Path) -> bool {
    p.is_dir() && !p.is_symlink()
}
impl Source {
    pub fn locate(input: &Path) -> Result<Self> {
        let root = input
            .canonicalize()
            .map_err(|_| "原目录不可用，请重新选择")?;
        let base = [
            root.join("US_Equities/parquet"),
            root.join("parquet"),
            root.clone(),
        ]
        .into_iter()
        .find(|p| {
            regular(p)
                && p.canonicalize().is_ok_and(|x| x.starts_with(&root))
                && MODES
                    .iter()
                    .any(|m| regular(&p.join(format!("daily_bars_{m}"))))
        })
        .ok_or("没有找到行情，请选择 QuantData、US_Equities 或 parquet 目录")?;
        let mut sets = vec![];
        for mode in MODES {
            if base.join(format!(".tmp_daily_bars_{mode}")).exists() {
                return Err(BUSY.into());
            }
            let dir = base.join(format!("daily_bars_{mode}"));
            if !regular(&dir) {
                continue;
            }
            let mut files = vec![];
            for entry in fs::read_dir(dir).map_err(|_| BUSY)? {
                let year = entry.map_err(|_| BUSY)?.path();
                let name = year.file_name().unwrap().to_string_lossy();
                if !name
                    .strip_prefix("year=")
                    .is_some_and(|s| s.len() == 4 && s.bytes().all(|c| c.is_ascii_digit()))
                {
                    continue;
                }
                if !regular(&year) {
                    return Err(SCHEMA.into());
                }
                for item in fs::read_dir(&year).map_err(|_| BUSY)? {
                    let file = item.map_err(|_| BUSY)?.path();
                    let n = file.file_name().unwrap().to_string_lossy();
                    if !n
                        .strip_prefix("data_")
                        .and_then(|s| s.strip_suffix(".parquet"))
                        .is_some_and(|s| !s.is_empty() && s.bytes().all(|x| x.is_ascii_digit()))
                    {
                        continue;
                    }
                    let m = file.symlink_metadata().map_err(|_| BUSY)?;
                    let path = file.to_str().ok_or(SCHEMA)?.to_string();
                    if !m.is_file()
                        || m.len() == 0
                        || path.contains(['*', '?', '['])
                        || !file.canonicalize().is_ok_and(|p| p.starts_with(&root))
                    {
                        return Err(SCHEMA.into());
                    }
                    files.push(Part {
                        path,
                        inode: m.ino(),
                        size: m.len(),
                        modified: (m.mtime(), m.mtime_nsec()),
                    });
                }
            }
            if files.is_empty() {
                return Err("日K分区为空或正在更新".into());
            }
            files.sort_by(|a, b| a.path.cmp(&b.path));
            sets.push(Dataset {
                mode: mode.into(),
                files,
            });
        }
        Ok(Self { root, sets })
    }
    pub fn check(&self) -> Result<()> {
        if Self::locate(&self.root).as_ref() == Ok(self) {
            Ok(())
        } else {
            Err(BUSY.into())
        }
    }
    pub fn dataset(&self, mode: &str) -> Result<&Dataset> {
        self.sets
            .iter()
            .find(|s| s.mode == mode)
            .ok_or("此数据源没有该复权口径".into())
    }
    pub fn catalog(&self) -> Result<Catalog> {
        let mut modes = vec![];
        for set in &self.sets {
            // Bind all required columns. These low-cardinality strings only need
            // a uniformity check, not four lexicographic extrema on every bar.
            // The CTE binds the partition paths ahead of the mode parameter.
            let sql = "WITH published AS (SELECT symbol, trade_date, open, high, low,
                close, volume, ingested_at, feed, adjustment FROM @bars)
                SELECT min(trade_date)::VARCHAR, max(trade_date)::VARCHAR, count(*),
                any_value(feed), count(DISTINCT feed), bool_and(adjustment = ?),
                typeof(any_value(trade_date)), count(adjustment) FROM published";
            let rows = set.query(sql, &[&set.mode], |r| {
                Ok((
                    r.get::<_, Option<String>>(0)?,
                    r.get::<_, Option<String>>(1)?,
                    r.get::<_, i64>(2)?,
                    r.get::<_, Option<String>>(3)?,
                    r.get::<_, i64>(4)?,
                    r.get::<_, Option<bool>>(5)?,
                    r.get::<_, String>(6)?,
                    r.get::<_, i64>(7)?,
                ))
            })?;
            let (Some(first), Some(last), count, Some(feed), feeds, uniform, ty, n) = &rows[0]
            else {
                return Err("行情为空".into());
            };
            if *uniform != Some(true) || ty != "DATE" || count != n {
                return Err("行情口径或交易日类型与分区不符".into());
            }
            modes.push(Coverage {
                mode: set.mode.clone(),
                first: first.clone(),
                last: last.clone(),
                rows: *count,
                feed: if *feeds == 1 {
                    feed.to_uppercase()
                } else {
                    "混合来源".into()
                },
            });
        }
        let mut symbols = vec![];
        for d in &self.sets {
            symbols.extend(d.query(
                "SELECT DISTINCT symbol FROM @bars WHERE symbol IS NOT NULL AND symbol<>''",
                &[],
                |r| r.get::<_, String>(0),
            )?);
        }
        symbols.sort_unstable();
        symbols.dedup();
        if symbols.is_empty() {
            return Err("行情没有有效代码".into());
        }
        self.check()?;
        Ok(Catalog {
            path: self.root.display().to_string(),
            latest: modes.iter().map(|m| m.last.clone()).max().unwrap(),
            modes,
            symbols,
        })
    }
}
pub fn marks(n: usize) -> String {
    vec!["?"; n].join(",")
}
impl Dataset {
    pub fn query<T>(
        &self,
        sql: &str,
        args: &[&str],
        map: impl FnMut(&Row<'_>) -> duckdb::Result<T>,
    ) -> Result<Vec<T>> {
        let run = || -> duckdb::Result<Vec<T>> {
            let db = Connection::open_in_memory()?;
            db.execute_batch("SET autoload_known_extensions=false; SET autoinstall_known_extensions=false; SET threads=4; SET temp_directory=''; SET memory_limit='1GB';")?;
            let table = format!(
                "read_parquet([{}], hive_partitioning=false)",
                marks(self.files.len())
            );
            let mut st = db.prepare(&sql.replace("@bars", &table))?;
            let params = self
                .files
                .iter()
                .map(|p| p.path.as_str())
                .chain(args.iter().copied());
            let output = st.query_map(params_from_iter(params), map)?.collect();
            output
        };
        run().map_err(|e| {
            #[cfg(test)]
            eprintln!("{e}");
            if e.to_string().to_lowercase().contains("lock") {
                BUSY.to_owned()
            } else {
                SCHEMA.to_owned()
            }
        })
    }
}

impl Source {
    fn parquet_dir(&self) -> &Path {
        Path::new(&self.sets[0].files[0].path)
            .ancestors()
            .nth(3)
            .unwrap()
    }
    pub fn minute_files(&self) -> Result<Vec<PathBuf>> {
        let dir = self.parquet_dir().join("intraday_5m");
        if !dir.try_exists().map_err(|e| e.to_string())? {
            return Ok(vec![]);
        }
        if dir.canonicalize().ok().as_ref() != Some(&dir)
            || !dir.starts_with(&self.root)
            || dir.to_string_lossy().contains(['*', '?', '[', ']'])
        {
            return Err("分钟目录路径无效".into());
        }
        let mut files = vec![];
        for y in fs::read_dir(&dir).map_err(|e| e.to_string())? {
            let year = y.map_err(|e| e.to_string())?;
            let key = year.file_name();
            if !key
                .to_str()
                .and_then(|k| k.strip_prefix("year="))
                .is_some_and(|s| s.len() == 4 && s.bytes().all(|b| b.is_ascii_digit()))
            {
                continue;
            }
            if !year.file_type().map_err(|e| e.to_string())?.is_dir() {
                continue;
            }
            for i in 0..32 {
                let f = year.path().join(format!("bucket={i}/bars.parquet"));
                if f.try_exists().map_err(|e| e.to_string())? {
                    if !f.is_file() || f.canonicalize().ok().as_ref() != Some(&f) {
                        return Err("分钟分区路径无效".into());
                    }
                    files.push(f);
                }
            }
        }
        files.sort();
        Ok(files)
    }
    pub fn lab_files(&self) -> serde_json::Value {
        let mut result = serde_json::json!({});
        for set in &self.sets {
            result[&set.mode] =
                serde_json::json!(set.files.iter().map(|p| &p.path).collect::<Vec<_>>());
        }
        let base = self.parquet_dir();
        for (name, rel) in [
            ("calendar", "calendar/us_trading_calendar.parquet"),
            ("actions", "corporate_actions/corporate_actions.parquet"),
            ("master", "security_master/current.parquet"),
        ] {
            let file = base.join(rel);
            if file.is_file()
                && file
                    .canonicalize()
                    .is_ok_and(|p| p == file && p.starts_with(&self.root))
            {
                result[name] = serde_json::json!([file]);
            }
        }
        result
    }

    /// Return a cheap read-only health summary for a data-health dashboard.
    /// Catalog construction scans parquet rows and is reserved for connection
    /// setup. This endpoint uses metadata captured during `locate` instead.
    pub fn health(&self) -> Result<serde_json::Value> {
        let current = Self::locate(&self.root).as_ref() == Ok(self);
        let mut issues = Vec::new();
        if !current {
            issues.push("数据目录在检查期间发生变化，请重新连接".to_string());
        }
        let modes: Vec<_> = self
            .sets
            .iter()
            .map(|set| {
                let bytes: u64 = set.files.iter().map(|p| p.size).sum();
                let latest = set
                    .files
                    .iter()
                    .map(|p| p.modified.0.saturating_mul(1_000_000_000) + p.modified.1)
                    .max()
                    .unwrap_or_default();
                let years: Vec<_> = set
                    .files
                    .iter()
                    .filter_map(|p| {
                        Path::new(&p.path)
                            .parent()
                            .and_then(|p| p.file_name())
                            .and_then(|n| n.to_str())
                            .and_then(|n| n.strip_prefix("year="))
                            .map(str::to_owned)
                    })
                    .collect();
                serde_json::json!({
                    "mode": set.mode,
                    "files": set.files.len(),
                    "bytes": bytes,
                    "firstYear": years.iter().min(),
                    "lastYear": years.iter().max(),
                    "latestModifiedNs": latest,
                })
            })
            .collect();
        let base = self.parquet_dir();
        let auxiliary = [
            (
                "calendar",
                base.join("calendar/us_trading_calendar.parquet"),
                true,
            ),
            (
                "corporateActions",
                base.join("corporate_actions/corporate_actions.parquet"),
                false,
            ),
            (
                "assetMaster",
                base.join("security_master/current.parquet"),
                false,
            ),
            ("intraday5m", base.join("intraday_5m"), false),
        ];
        let auxiliary: Vec<_> = auxiliary
            .into_iter()
            .map(|(name, path, required)| {
                let present = path.is_file() || path.is_dir();
                if required && !present {
                    issues.push(format!("缺少必需数据文件 {name}"));
                }
                serde_json::json!({
                    "name": name,
                    "present": present,
                    "required": required,
                })
            })
            .collect();
        let status = if !current {
            "stale"
        } else if issues.is_empty() {
            "healthy"
        } else {
            "degraded"
        };
        Ok(serde_json::json!({
            "schema": "stn.data-health/v1",
            "status": status,
            "checkedAt": chrono::Utc::now().to_rfc3339(),
            "source": self.root,
            "modes": modes,
            "auxiliary": auxiliary,
            "issues": issues,
            "fallback": {
                "policy": "只读本地已发布分区，不在数据缺失时静默切换供应商",
                "provider": "分区 feed 字段由目录审计/回测逐行核验",
            },
        }))
    }
}
