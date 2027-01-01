// Only the manager can write SQLite. Each simulation has an isolated child and a frozen source.
use crate::{
    app_dir, current,
    source::{Result, Source},
    worker, Library,
};
use serde_json::{json, Value as V};
use std::{
    collections::VecDeque,
    fs,
    io::{BufRead, BufReader, Write},
    path::PathBuf,
    process::{Child, Command, Stdio},
    sync::{Arc, Mutex},
    thread,
    time::{Duration, Instant},
};
use tauri::{Manager, State};

/// Keep subprocess diagnostics useful while preventing local paths and common
/// credential-shaped values from leaking into the webview or persisted run log.
/// Python exceptions are intentionally summarized to a bounded single payload.
fn sanitize_process_error(raw: &str) -> String {
    let home = std::env::var("HOME").unwrap_or_default();
    let mut text = raw.replace('\r', "");
    if !home.is_empty() {
        text = text.replace(&home, "~");
    }
    let mut lines = Vec::new();
    for line in text.lines().map(str::trim).filter(|line| !line.is_empty()) {
        let lower = line.to_ascii_lowercase();
        if lower.contains("authorization:")
            || lower.contains("api_key=")
            || lower.contains("apikey=")
            || lower.contains("access_token=")
            || lower.contains("password=")
            || lower.contains("secret=")
        {
            lines.push("[已隐藏敏感诊断]".to_string());
        } else if !lines.iter().any(|item| item == line) {
            lines.push(line.to_string());
        }
        if lines.len() >= 12 {
            break;
        }
    }
    let mut result = if lines.is_empty() {
        "子进程未返回诊断信息".to_string()
    } else {
        lines.join("\n")
    };
    if result.len() > 1800 {
        let mut cut = 1800 - '…'.len_utf8();
        while !result.is_char_boundary(cut) {
            cut -= 1;
        }
        result.truncate(cut);
        result.push('…');
    }
    result
}

#[derive(Clone)]
struct Paths {
    root: PathBuf,
    db: PathBuf,
}
impl Paths {
    fn new(app: &tauri::AppHandle) -> Result<Self> {
        let root = app
            .path()
            .resource_dir()
            .map_err(|_| "资源目录不可用")?
            .join("Backtest");
        #[cfg(debug_assertions)]
        let root = if root.exists() {
            root
        } else {
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../.tools/dev")
                .canonicalize()
                .map_err(|_| "先准备 Python 环境")?
        };
        let dir = app_dir(app)?.join("Lab");
        fs::create_dir_all(dir.join("Strategies")).map_err(|e| e.to_string())?;
        Ok(Self {
            root,
            db: dir.join("lab.sqlite"),
        })
    }
    fn python(&self) -> PathBuf {
        self.root.join("runtime/bin/python3.13")
    }
    fn store(&self, op: &str, data: &V) -> Result<V> {
        let mut child = Command::new(self.python())
            .arg("-IB")
            .arg(self.root.join(if op == "intraday" {
                "lab/intervals.py"
            } else {
                "lab/store.py"
            }))
            .arg(&self.db)
            .arg(op)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| format!("Python 启动失败 {e}"))?;
        serde_json::to_writer(std::io::BufWriter::new(child.stdin.take().unwrap()), data)
            .map_err(|e| e.to_string())?;
        let out = child.wait_with_output().map_err(|e| e.to_string())?;
        if !out.status.success() {
            return Err(sanitize_process_error(&String::from_utf8_lossy(
                &out.stderr,
            )));
        }
        serde_json::from_slice(&out.stdout).map_err(|e| e.to_string())
    }
}
// Mark the native queue active even while LEAN emits no progress events.
// A fresh mtime is a short lease, so a crash cannot disable research forever.
struct BacktestLease {
    stop: std::sync::mpsc::Sender<()>,
    join: Option<thread::JoinHandle<()>>,
}
impl BacktestLease {
    fn start(p: &Paths) -> Self {
        let marker =
            p.db.parent()
                .unwrap()
                .parent()
                .unwrap()
                .join("Research/backtest.busy");
        let _ = fs::create_dir_all(marker.parent().unwrap());
        let (stop, rx) = std::sync::mpsc::channel();
        let join = thread::spawn(move || {
            loop {
                let _ = fs::write(&marker, b"busy");
                if !matches!(
                    rx.recv_timeout(Duration::from_secs(30)),
                    Err(std::sync::mpsc::RecvTimeoutError::Timeout)
                ) {
                    break;
                }
            }
            let _ = fs::remove_file(marker);
        });
        Self {
            stop,
            join: Some(join),
        }
    }
}
impl Drop for BacktestLease {
    fn drop(&mut self) {
        let _ = self.stop.send(());
        if let Some(t) = self.join.take() {
            let _ = t.join();
        }
    }
}

struct Item {
    job: V,
    source: Source,
}
#[derive(Default)]
struct Queue {
    items: VecDeque<Item>,
    id: String,
    active: Option<Arc<Mutex<Child>>>,
    closed: bool,
    busy: bool,
    cancel: bool,
    status: V,
    start: Option<Instant>,
    defaults: Option<V>,
}
#[derive(Clone, Default)]
pub struct Lab(Arc<Mutex<Queue>>);
impl Lab {
    pub fn stop(&self) {
        let mut q = self.0.lock().unwrap();
        q.closed = true;
        if let Some(child) = &q.active {
            let _ = child.lock().unwrap().kill();
        }
    }
    fn live(&self) -> V {
        let (mut v, pid) = {
            let q = self.0.lock().unwrap();
            let mut v = q.status.clone();
            let Some(start) = q.start else { return V::Null };
            v["id"] = json!(q.id);
            v["elapsed"] = json!(start.elapsed().as_secs_f64());
            let pid = q.active.as_ref().map(|p| p.lock().unwrap().id());
            (v, pid)
        };
        if let Some(pid) = pid {
            if let Ok(out) = Command::new("/bin/ps")
                .args(["-o", "%cpu=,rss=", "-p", &pid.to_string()])
                .output()
            {
                let text = String::from_utf8_lossy(&out.stdout);
                let parts: Vec<_> = text.split_whitespace().collect();
                if parts.len() == 2 {
                    v["cpu"] = json!(parts[0]);
                    v["mb"] = json!(parts[1].parse::<usize>().unwrap_or(0) / 1024);
                }
            }
        }
        v
    }
    fn cancel(&self, p: &Paths, id: &str) -> Result<V> {
        let mut q = self.0.lock().unwrap();
        if q.id == id && q.busy {
            q.cancel = true;
            if let Some(child) = &q.active {
                let _ = child.lock().unwrap().kill();
            }
            return Ok(V::Null);
        }
        if let Some(i) = q.items.iter().position(|item| item.job["id"] == id) {
            q.items.remove(i);
            drop(q);
            p.store("finish", &json!({"id":id,"status":"取消"}))?;
        }
        Ok(V::Null)
    }
    fn push(&self, p: Paths, src: Source, jobs: V) -> Result<V> {
        let mut q = self.0.lock().unwrap();
        let mut ids = vec![];
        for job in jobs.as_array().ok_or("任务格式错误")? {
            ids.push(job["id"].clone());
            q.items.push_back(Item {
                job: job.clone(),
                source: src.clone(),
            })
        }
        if !q.busy {
            q.busy = true;
            let lab = self.clone();
            thread::spawn(move || lab.dispatch(p));
        }
        Ok(json!(ids))
    }
    fn dispatch(&self, p: Paths) {
        loop {
            let started = Instant::now();
            let (id, item) = {
                let mut q = self.0.lock().unwrap();
                if q.closed {
                    return;
                }
                let Some(item) = q.items.pop_front() else {
                    q.busy = false;
                    q.start = None;
                    q.id.clear();
                    return;
                };
                q.id = item.job["id"].as_str().unwrap().into();
                q.cancel = false;
                q.start = Some(started);
                q.status = json!({"progress":0,"detail":"检查数据版本"});
                (q.id.clone(), item)
            };
            let begin =
                json!({"id":id,"status":"运行","started":chrono::Local::now().to_rfc3339()});
            let result = p
                .store("finish", &begin)
                .and_then(|_| self.simulate(&p, item));
            let cancelled = {
                let mut q = self.0.lock().unwrap();
                q.active = None;
                q.cancel
            };
            let mut update = json!({"id":id,"duration":started.elapsed().as_secs_f64()});
            if cancelled {
                update["status"] = json!("取消")
            } else {
                match result {
                    Ok(v) => {
                        update["status"] = json!("完成");
                        update["result"] = v
                    }
                    Err(e) => {
                        update["status"] = json!("失败");
                        update["error"] = json!(e)
                    }
                }
            }
            if let Err(e) = p.store("finish", &update) {
                let _ = p.store("finish", &json!({"id":id,"status":"失败","error":e}));
            }
        }
    }
    fn simulate(&self, p: &Paths, mut item: Item) -> Result<V> {
        item.source.check()?;
        let _busy = BacktestLease::start(p);
        if item.job["resolve"] == true {
            item.job["config"] = p.store("resolve", &json!({"id":item.job["id"]}))?;
        }
        let mut files = item.source.lab_files();
        if let Some(parts) = item.job.get("minuteFiles") {
            files["minutes"] = parts.clone();
        }
        let scratch = tempfile::Builder::new()
            .prefix("stn-lean-")
            .tempdir()
            .map_err(|e| e.to_string())?;
        let dir = scratch.path().canonicalize().map_err(|e| e.to_string())?;
        if item.job["config"]["signals"] == true {
            // Only this queue knows the new per-run scratch directory. The
            // renderer cannot pick a path or retrieve arbitrary frame data.
            item.job["channelSnapshot"] = p.store(
                "channel_snapshot",
                &json!({"id":item.job["id"],"directory":dir}),
            )?;
        }
        let mut policy = format!(
            r#"(version 1)(allow default)(deny network*)(deny file-write*)(deny process-fork)(allow file-write-data (literal "/dev/null"))
       (deny file-read-data (subpath "/Users")(subpath "/Volumes")(subpath "/private/var/folders")(subpath "/private/tmp")(subpath "/Applications"))(allow file-read-data (subpath "/System")(subpath "/usr/lib")(subpath "/dev")
       (subpath "/private/var/db/timezone")(literal "/private/etc/localtime")(subpath {})"#,
            json!(p.root)
        );
        let asof_raw = item.job["channelSnapshot"]["index"]["priceAdjustment"] == "asof_raw";
        for (group, paths) in files.as_object().unwrap() {
            // The task fingerprint still observes partition metadata. A raw
            // signal job must not read vendor-adjusted quote data itself.
            if asof_raw && matches!(group.as_str(), "all" | "split") {
                continue;
            }
            for file in paths.as_array().unwrap() {
                policy.push_str(&format!("(literal {file})"));
            }
        }
        policy.push_str(&format!(
            " (subpath {}))(allow file-write* (subpath {}))",
            json!(dir),
            json!(dir)
        ));
        item.job["files"] = files;
        let mut process = Command::new("/usr/bin/sandbox-exec")
            .args(["-p", &policy])
            .arg(p.python())
            .arg("-IBu")
            .arg(p.root.join("lab/worker.py"))
            .env_clear()
            .env("LANG", "en_US.UTF-8")
            .env("TMPDIR", &dir)
            .current_dir(&dir)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| e.to_string())?;
        let input = process.stdin.take().unwrap();
        let output = process.stdout.take().unwrap();
        let stderr = process.stderr.take().unwrap();
        let err = thread::spawn(move || {
            let mut s = String::new();
            for line in BufReader::new(stderr)
                .lines()
                .map_while(std::result::Result::ok)
            {
                // A long series of rejected orders can hide the final runtime error.
                s.push_str(&line);
                s.push('\n');
                if s.len() > 8192 {
                    let from = s.floor_char_boundary(s.len() - 6000);
                    s.drain(..from);
                }
            }
            s
        });
        let child = Arc::new(Mutex::new(process));
        {
            let mut q = self.0.lock().unwrap();
            if q.cancel || q.closed {
                let _ = child.lock().unwrap().kill();
            }
            q.active = Some(child.clone());
        }
        let mut input = std::io::BufWriter::new(input);
        let _ = serde_json::to_writer(&mut input, &item.job);
        let _ = input.flush();
        drop(input);
        let mut error = None;
        let mut diagnostic = String::new();
        let mut stack = 0;
        for line in BufReader::new(output)
            .lines()
            .map_while(std::result::Result::ok)
        {
            if let Some(payload) = line.strip_prefix("@STN ") {
                if let Ok(v) = serde_json::from_str::<V>(payload) {
                    if v.get("progress").is_some() {
                        self.0.lock().unwrap().status = v;
                    } else if let Some(e) = v["error"].as_str() {
                        error = Some(e.to_string());
                    }
                }
            } else if line.contains("Runtime Error:")
                || line.contains("Initialize() Error:")
                || line.contains("ERROR:: Engine.Run()")
                || line.contains("Unhandled exception")
            {
                diagnostic = line;
                stack = 16;
            } else if stack > 0 && diagnostic.len() < 3500 {
                diagnostic.push('\n');
                diagnostic.push_str(&line);
                stack -= 1;
            }
        }
        let status = child.lock().unwrap().wait().map_err(|e| e.to_string())?;
        let text = err.join().unwrap_or_default();
        if let Some(e) = error {
            return Err(e);
        }
        if !status.success() || !diagnostic.is_empty() {
            return Err(sanitize_process_error(&format!(
                "LEAN 进程退出 {status} {diagnostic} {text}"
            )));
        }
        item.source.check()?;
        let file = dir.join("report.json");
        let meta = file
            .symlink_metadata()
            .map_err(|e| format!("缺少 LEAN 报告 {e} {text}"))?;
        if !meta.is_file() || meta.len() > 500_000_000 {
            return Err("LEAN 报告无效或超过 500 MB".into());
        }
        let data = fs::read(file).map_err(|e| e.to_string())?;
        serde_json::from_slice(&data).map_err(|e| format!("LEAN 报告格式异常 {e}"))
    }
}

#[tauri::command]
pub async fn lab(
    app: tauri::AppHandle,
    state: State<'_, Lab>,
    market: State<'_, Library>,
    op: String,
    mut data: V,
) -> Result<V> {
    let p = Paths::new(&app)?;
    let service = state.inner().clone();
    if op == "import" {
        let picker = rfd::AsyncFileDialog::new();
        let choice = if data["folder"] == true {
            picker.pick_folder().await
        } else {
            picker.add_filter("Python", &["py"]).pick_file().await
        };
        let Some(file) = choice else {
            return Ok(V::Null);
        };
        data = json!({"path":file.path()});
    }
    let source = if matches!(
        op.as_str(),
        "submit" | "intraday" | "health" | "research_cuts"
    ) {
        Some(current(market)?)
    } else {
        None
    };
    worker(move || {
        let dir = p.db.parent().unwrap().join("Strategies");
        match op.as_str() {
            "init" => {
                let mut q = service.0.lock().unwrap();
                if let Some(defaults) = &q.defaults {
                    return Ok(defaults.clone());
                }
                let d = p.store("init", &json!({}))?;
                q.defaults = Some(d.clone());
                Ok(d)
            }
            "list" => {
                let mut v = p.store("list", &json!({}))?;
                v["live"] = service.live();
                Ok(v)
            }
            "intraday" => {
                if !data.is_object() {
                    return Err("分钟请求无效".into());
                }
                data["files"] = json!(source.unwrap().minute_files()?);
                p.store("intraday", &data)
            }
            "health" => source.unwrap().health(),
            "research_cuts" => {
                let src = source.unwrap();
                src.check()?;
                let cuts = data["cuts"].as_object().ok_or("缺少研究快照")?;
                if cuts.is_empty() || cuts.len() > 252 {
                    return Err("仅支持导入 1–252 个交易日的研究快照".into());
                }
                // Only the native library may select the calendar file.
                data["calendar"] = src.lab_files()["calendar"].take();
                p.store(&op, &data)
            }
            "submit" => {
                let src = source.unwrap();
                src.check()?;
                let items = data["items"].as_array().ok_or("任务格式错误")?;
                if items.is_empty() || items.len() > 128 || data["confirmed"] != true {
                    return Err("需确认执行 1–128 个任务".into());
                }
                data["minutes"] = if items.iter().any(|it| it["config"]["intraday"] == true) {
                    json!(src.minute_files()?)
                } else {
                    V::Null
                };
                data["files"] = src.lab_files();
                let jobs = p.store("submit", &data)?;
                service.push(p, src, jobs)
            }
            "cancel" => service.cancel(&p, data["id"].as_str().ok_or("任务不存在")?),
            "openWorkspace" => {
                Command::new("/usr/bin/open")
                    .arg(dir)
                    .spawn()
                    .map_err(|e| e.to_string())?;
                Ok(V::Null)
            }
            "workspace" => p.store("workspace", &json!({"path":dir})),
            "local" => {
                let path = dir
                    .join(data["name"].as_str().ok_or("缺少目录名")?)
                    .canonicalize()
                    .map_err(|e| e.to_string())?;
                if path.parent() != Some(dir.as_path()) {
                    return Err("无效的策略路径".into());
                }
                p.store("import", &json!({"path":path}))
            }
            "channel_catalog" | "model" | "import" | "check" | "save" | "versions" | "preset"
            | "snapshot" | "result" | "manifest" | "plan" | "compact" | "delete" | "edit"
            | "paper" => p.store(&op, &data),
            _ => Err("操作不支持".into()),
        }
    })
    .await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn subprocess_errors_are_bounded_and_redacted() {
        let home = std::env::var("HOME").unwrap_or_else(|_| "/Users/tester".into());
        let raw = format!(
            "Traceback (most recent call last):\n  File {home}/secret.py\npassword=hunter2\napi_key=abc123\nRuntimeError: failed"
        );
        let safe = sanitize_process_error(&raw);
        assert!(!safe.contains("hunter2"));
        assert!(!safe.contains("abc123"));
        assert!(!safe.contains(&home));
        assert!(safe.contains("RuntimeError: failed"));
        assert!(safe.len() <= 1800);
    }

    #[test]
    fn subprocess_errors_keep_a_bounded_summary() {
        let raw = (0..100)
            .map(|_| "diagnostic line")
            .collect::<Vec<_>>()
            .join("\n");
        let safe = sanitize_process_error(&raw);
        assert!(safe.len() <= 1800);
        assert!(safe.lines().count() <= 12);
        let translated = sanitize_process_error(&format!("A{}", "行情".repeat(900)));
        assert!(translated.ends_with('…'));
        assert!(translated.len() <= 1800);
    }

    #[test]
    #[ignore = "requires LAB_RUNTIME, LAB_SOURCE and LAB_CHANNEL_WATCH (June 2026)"]
    fn packaged_channels() {
        // No real Lab, Reversal or Research state is touched. Only clone a
        // fixed-watch snapshot and read published Parquet through Source.
        let temp = tempfile::tempdir().unwrap();
        let watch = temp.path().join("Reversal/v7/signals.sqlite");
        fs::create_dir_all(watch.parent().unwrap()).unwrap();
        fs::create_dir_all(temp.path().join("Lab")).unwrap();
        fs::copy(std::env::var_os("LAB_CHANNEL_WATCH").unwrap(), &watch).unwrap();
        let p = Paths {
            root: PathBuf::from(std::env::var_os("LAB_RUNTIME").unwrap())
                .canonicalize()
                .unwrap(),
            db: temp.path().join("Lab/lab.sqlite"),
        };
        let src = Source::locate(&PathBuf::from(std::env::var_os("LAB_SOURCE").unwrap())).unwrap();
        p.store("init", &json!({})).unwrap();
        let catalog = p
            .store("channel_catalog", &json!({"signalSource":"watch"}))
            .unwrap();
        assert_eq!(catalog["ready"], true, "{catalog}");
        let code = r#"def on_close(ctx):
    for s,r in ctx.signals.items():
        if r['day'] != ctx.date or 'future_result' in r:
            raise ValueError("Wrong session")
        if r['v18_first'] and s not in ctx.positions:
            ctx.channel_entry(s,.25,version="1.8",take_mid=True)
"#;
        let strategy = p
            .store(
                "save",
                &json!({"name":"channels","project":{"main.py":code}}),
            )
            .unwrap();
        let cfg = json!({"signals":true,"dayProtection":true,"symbols":["MRNA","NVDA"],
            "start":"2026-06-01","end":"2026-06-30","maxDays":10,"takeProfit":0.05,"feeBps":5});
        let lab = Lab::default();
        let run = |item: V| {
            let jobs = p
                .store("submit", &json!({"items":[item],"files":src.lab_files()}))
                .unwrap();
            let ids = lab.push(p.clone(), src.clone(), jobs).unwrap();
            let start = Instant::now();
            while lab.0.lock().unwrap().busy {
                assert!(start.elapsed().as_secs() < 180);
                thread::sleep(Duration::from_millis(120));
            }
            let runs = p.store("list", &json!({})).unwrap();
            let row = &runs["runs"][0];
            assert_eq!(row["status"], "完成", "{}", row["error"]);
            let result = p.store("result", &json!({"id":ids[0]})).unwrap();
            let audit = &result["audit"]["execution"];
            assert!(audit["checkedOpenEntries"].as_u64().unwrap() > 0);
            assert_eq!(audit["fills"], audit["checkedPrices"]);
            assert!(audit["maxNavError"].as_f64().unwrap() < 0.01);
            assert_eq!(
                row["manifest"]["channels"]["fingerprint"],
                result["audit"]["channels"]["fingerprint"]
            );
            (ids[0].clone(), result)
        };
        let (id, first) = run(
            json!({"id":strategy["id"],"version":1,"config":cfg,"channelCatalog":catalog["fingerprint"]}),
        );
        fs::remove_file(watch).unwrap();
        let (_, replay) = run(json!({"fromRun":id,"config":cfg}));
        for key in ["metrics", "days", "trades", "orders"] {
            assert_eq!(first[key], replay[key], "replay mismatch {key}");
        }
    }

    #[test]
    #[ignore = "requires a packaged runtime and the configured local dataset"]
    fn packaged_spy() {
        let root = PathBuf::from(std::env::var_os("LAB_RUNTIME").unwrap())
            .canonicalize()
            .unwrap();
        let dir = PathBuf::from(std::env::var_os("LAB_VERIFY").unwrap());
        let p = Paths {
            root,
            db: dir.join("lab.sqlite"),
        };
        assert!(!p.db.exists());
        let src = Source::locate(&PathBuf::from(std::env::var_os("LAB_SOURCE").unwrap())).unwrap();
        p.store("init", &json!({})).unwrap();
        let db = p.store("list", &json!({})).unwrap();
        let s = db["strategies"]
            .as_array()
            .unwrap()
            .iter()
            .find(|s| s["name"] == "SPY 买入持有")
            .unwrap();
        let items = json!([{"id":s["id"],"version":s["version"],"config":{"symbols":["SPY"],"market":false,
            "start":"2022-01-01","end":"2025-12-31","capital":100000,"benchmark":"SPY","mode":"raw",
            "intraday":true,"dividend":"payable","params":{"weight":0.95}}}]);
        let jobs = p
            .store("submit", &json!({"items":items,"files":src.lab_files(),"minutes":src.minute_files().unwrap()}))
            .unwrap();
        let lab = Lab::default();
        let ids = lab.push(p.clone(), src, jobs).unwrap();
        let start = Instant::now();
        while lab.0.lock().unwrap().busy {
            assert!(start.elapsed().as_secs() < 180);
            thread::sleep(std::time::Duration::from_millis(150));
        }
        let db = p.store("list", &json!({})).unwrap();
        let runs = db["runs"].as_array().unwrap();
        assert_eq!(runs.len(), 1);
        let run = &runs[0];
        println!(
            "SPY {} {} {} {}",
            run["engine"], run["status"], run["duration"], run["error"]
        );
        assert_eq!(run["status"], "完成");
        assert!(run["engine"].as_str().unwrap().starts_with("LEAN/"));
        let result = p.store("result", &json!({"id":ids[0]})).unwrap();
        let compact = p.store("compact", &json!({"id":ids[0]})).unwrap();
        assert_eq!(
            result["days"].as_array().unwrap().len(),
            compact["curve"].as_object().unwrap().len()
        );
        assert_eq!(result["days"].as_array().unwrap().len(), 1003);
        println!("SPY minute audit {}", result["audit"]);
        assert!(result["audit"]["minuteBars"].as_u64().unwrap() > 77000);
    }

    #[test]
    #[ignore = "optional wider regression suite, never runs from verify.sh"]
    fn packaged_lab() {
        let root = PathBuf::from(std::env::var_os("LAB_RUNTIME").unwrap())
            .canonicalize()
            .unwrap();
        let dir = PathBuf::from(std::env::var_os("LAB_VERIFY").unwrap());
        fs::create_dir_all(&dir).unwrap();
        let p = Paths {
            root,
            db: dir.join("lab.sqlite"),
        };
        assert!(!p.db.exists(), "use a new verification directory");
        let src = Source::locate(&PathBuf::from(std::env::var_os("LAB_SOURCE").unwrap())).unwrap();
        p.store("init", &json!({})).unwrap();
        let db = p.store("list", &json!({})).unwrap();
        let mut items = vec![];
        for s in db["strategies"].as_array().unwrap().iter().rev() {
            let mut config = json!({});
            if s["name"] == "多股等权" {
                config = json!({"symbols":["MSFT","NVDA","AAPL"],"frequency":"month"})
            }
            if s["name"] == "截面动量" {
                config = json!({"market":true,"start":"2024-01-01","end":"2024-02-29","frequency":"week"})
            }
            items.push(json!({"id":s["id"],"version":s["version"],"config":config}));
        }
        let mut base = items[1].clone();
        base["name"] = json!("双均线交叉");
        base["config"]["params"] = json!({"fast":10,"slow":40,"weight":0.9});
        let walk=p.store("plan",&json!({"base":base,"spec":{"kind":"Walk-forward","train":24,"validation":6,"test":6,"axes":{"fast":[5,10,15]}}})).unwrap();
        assert_eq!(walk.as_array().unwrap().len(), 18);
        items.extend(walk.as_array().unwrap().iter().cloned());
        let jobs = p
            .store("submit", &json!({"items":items,"files":src.lab_files()}))
            .unwrap();
        let lab = Lab::default();
        let ids = lab.push(p.clone(), src.clone(), jobs).unwrap();
        let start = Instant::now();
        while lab.0.lock().unwrap().busy {
            assert!(start.elapsed().as_secs() < 600);
            thread::sleep(std::time::Duration::from_millis(250));
        }
        let runs = p.store("list", &json!({})).unwrap()["runs"].take();
        fs::write(
            dir.join("runs.json"),
            serde_json::to_string_pretty(&runs).unwrap(),
        )
        .unwrap();
        for r in runs.as_array().unwrap() {
            println!(
                "{} {} {:?} {} {}",
                r["name"], r["status"], r["duration"], r["metrics"]["final"], r["error"]
            );
        }
        assert!(runs
            .as_array()
            .unwrap()
            .iter()
            .all(|r| r["status"] == "完成"
                && r["engine"].as_str().unwrap_or("").starts_with("LEAN/")));
        for id in ids.as_array().unwrap() {
            let compact = p.store("compact", &json!({"id":id})).unwrap();
            let result = p.store("result", &json!({"id":id})).unwrap();
            assert_eq!(
                compact["curve"].as_object().unwrap().len(),
                result["days"].as_array().unwrap().len()
            );
            assert!(!result["orders"].as_array().unwrap().is_empty());
            for d in result["days"].as_array().unwrap() {
                let v = d["cash"].as_f64().unwrap()
                    + d["receivable"].as_f64().unwrap()
                    + d["holdings"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .map(|h| h["qty"].as_f64().unwrap() * h["price"].as_f64().unwrap())
                        .sum::<f64>();
                assert!((v - d["equity"].as_f64().unwrap()).abs() < 0.00001)
            }
        }
        // A separate scratch DB keeps cancellation and failure fixtures out of research results.
        let ctrl = Paths {
            root: p.root,
            db: dir.join("control.sqlite"),
        };
        ctrl.store("init", &json!({})).unwrap();
        let slow=ctrl.store("save",&json!({"name":"slow","project":{"main.py":"import time\ndef on_close(ctx): time.sleep(1)"}})).unwrap();
        let broken=ctrl.store("save",&json!({"name":"fail","project":{"main.py":"def on_close(ctx): raise RuntimeError('intentional')"}})).unwrap();
        let cases = [&slow, &slow, &broken].map(|s| json!({"id":s["id"],"version":1,"config":{}}));
        let todo = ctrl
            .store("submit", &json!({"items":cases,"files":src.lab_files()}))
            .unwrap();
        let ids = lab.push(ctrl.clone(), src, todo).unwrap();
        while lab.0.lock().unwrap().active.is_none() {
            assert!(start.elapsed().as_secs() < 600);
            thread::sleep(std::time::Duration::from_millis(10));
        }
        lab.cancel(&ctrl, ids[1].as_str().unwrap()).unwrap();
        lab.cancel(&ctrl, ids[0].as_str().unwrap()).unwrap();
        while lab.0.lock().unwrap().busy {
            assert!(start.elapsed().as_secs() < 600);
            thread::sleep(std::time::Duration::from_millis(50));
        }
        let list = ctrl.store("list", &json!({})).unwrap();
        let records = list["runs"].as_array().unwrap();
        assert_eq!(records.iter().filter(|r| r["status"] == "取消").count(), 2);
        assert!(
            records
                .iter()
                .any(|r| r["status"] == "失败"
                    && r["error"].as_str().unwrap().contains("intentional"))
        );
    }
    #[test]
    #[ignore = "requires local Qlib signals and a packaged LEAN runtime"]
    fn packaged_model() {
        let scratch = tempfile::tempdir().unwrap();
        let p = Paths {
            root: PathBuf::from(std::env::var_os("LAB_RUNTIME").unwrap())
                .canonicalize()
                .unwrap(),
            db: scratch.path().join("test.sqlite"),
        };
        let src = Source::locate(&PathBuf::from(std::env::var_os("LAB_SOURCE").unwrap())).unwrap();
        let model: V =
            serde_json::from_slice(&fs::read(std::env::var_os("LAB_SIGNALS").unwrap()).unwrap())
                .unwrap();
        p.store("init", &json!({})).unwrap();
        let saved = p.store("model", &model["value"]).unwrap();
        assert_eq!(saved["check"]["issues"], json!([]));
        let preset = &p.store("list", &json!({})).unwrap()["presets"][0];
        let items = json!([{"id":saved["id"],"version":1,"config":preset["config"]}]);
        let jobs = p
            .store("submit", &json!({"items":items,"files":src.lab_files()}))
            .unwrap();
        let lab = Lab::default();
        let ids = lab.push(p.clone(), src, jobs).unwrap();
        let start = Instant::now();
        while lab.0.lock().unwrap().busy {
            assert!(start.elapsed().as_secs() < 180);
            thread::sleep(std::time::Duration::from_millis(150));
        }
        let run = &p.store("list", &json!({})).unwrap()["runs"][0];
        assert_eq!(run["status"], "完成", "{}", run["error"]);
        let result = p.store("result", &json!({"id":ids[0]})).unwrap();
        println!(
            "Model LEAN: {} days, {} trades",
            result["days"].as_array().unwrap().len(),
            result["trades"].as_array().unwrap().len()
        );
        assert!(!result["trades"].as_array().unwrap().is_empty());
    }
}
