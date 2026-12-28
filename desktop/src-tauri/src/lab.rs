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
    time::Instant,
};
use tauri::{Manager, State};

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
            return Err(String::from_utf8_lossy(&out.stderr).trim().into());
        }
        serde_json::from_slice(&out.stdout).map_err(|e| e.to_string())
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
        let mut policy = format!(
            r#"(version 1)(allow default)(deny network*)(deny file-write*)(deny process-fork)(allow file-write-data (literal "/dev/null"))
       (deny file-read-data (subpath "/Users")(subpath "/Volumes")(subpath "/private/var/folders")(subpath "/private/tmp")(subpath "/Applications"))(allow file-read-data (subpath "/System")(subpath "/usr/lib")(subpath "/dev")
       (subpath "/private/var/db/timezone")(literal "/private/etc/localtime")(subpath {})"#,
            json!(p.root)
        );
        for paths in files.as_object().unwrap().values() {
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
                if s.len() < 4000 {
                    s.push_str(&line);
                    s.push('\n')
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
            return Err(format!("LEAN 进程退出 {status} {diagnostic} {text}"));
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
    let source = if op == "submit" || op == "intraday" {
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
            "import" | "check" | "save" | "versions" | "preset" | "snapshot" | "result"
            | "plan" | "compact" | "delete" | "edit" => p.store(&op, &data),
            _ => Err("操作不支持".into()),
        }
    })
    .await
}

#[cfg(test)]
mod tests {
    use super::*;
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
}
