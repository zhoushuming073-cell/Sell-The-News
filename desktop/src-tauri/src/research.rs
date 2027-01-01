use crate::{app_dir, current, source::Result, worker, Library};
use serde_json::Value;
use std::{
    io::{BufRead, BufReader, Write},
    process::{Child, Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
};
use tauri::{Emitter, Manager, State};

fn subscription(op: &str, data: &Value) -> Result<Vec<u8>> {
    let request = match op {
        "macro_subscribe" => serde_json::json!({"op": op}),
        "stock_subscribe" => {
            let id = data["id"]
                .as_str()
                .filter(|s| {
                    !s.is_empty()
                        && s.len() <= 96
                        && s.bytes()
                            .all(|c| c.is_ascii_alphanumeric() || b"_.:-".contains(&c))
                })
                .ok_or("行情订阅编号无效")?;
            let symbols = data["symbols"]
                .as_array()
                .filter(|rows| rows.len() <= 128)
                .ok_or("行情订阅最多 128 项")?;
            if !symbols.iter().all(|v| {
                v.as_str().is_some_and(|s| {
                    !s.is_empty()
                        && s.len() <= 15
                        && s.as_bytes()[0].is_ascii_alphabetic()
                        && s.bytes()
                            .all(|c| c.is_ascii_alphanumeric() || b".-".contains(&c))
                })
            }) {
                return Err("无效的行情代码".into());
            }
            serde_json::json!({"op":op, "id":id, "symbols":symbols})
        }
        _ => return Err("未知行情请求".into()),
    };
    let mut encoded = serde_json::to_vec(&request).map_err(|_| "行情请求无效")?;
    encoded.push(b'\n');
    Ok(encoded)
}

fn quote_frame(line: &[u8]) -> Option<(&'static str, Value)> {
    if line.len() > 262144 {
        return None;
    }
    let mut msg: Value = serde_json::from_slice(line).ok()?;
    let event = match msg["channel"].as_str()? {
        "stn:stock-quote" => "stn:stock-quote",
        "stn:macro-quote" => "stn:macro-quote",
        _ => return None,
    };
    let data = msg["payload"].take();
    data.is_object().then_some((event, data))
}

fn relay_quotes(app: tauri::AppHandle, out: std::process::ChildStdout) {
    // Only the trusted calendar child can publish one of two quote event types.
    // Never relay diagnostic text or grant the renderer event emission access.
    std::thread::spawn(move || {
        for line in BufReader::new(out)
            .split(b'\n')
            .map_while(std::result::Result::ok)
        {
            if let Some((channel, payload)) = quote_frame(&line) {
                let _ = app.emit_to("main", channel, payload);
            }
        }
    });
}

#[derive(Default)]
pub struct Collector {
    news: Mutex<Option<Child>>,
    pages: Mutex<Option<Child>>,
    session: Mutex<Option<tempfile::TempDir>>,
    calendar: Mutex<Option<Child>>,
    stopping: AtomicBool,
    reviewing: AtomicBool,
}
impl Collector {
    pub fn stop(&self) {
        self.stopping.store(true, Ordering::Release);
        Self::halt(&self.news);
        Self::halt(&self.calendar);
        Self::halt(&self.pages);
        self.session.lock().unwrap().take();
    }
    // One local text cache per app session, shared even when news polling is paused.
    fn pages(&self, app: &tauri::AppHandle) -> Result<std::path::PathBuf> {
        let mut session = self.session.lock().unwrap();
        if session.is_none() {
            let folder = tempfile::Builder::new()
                .prefix("stn-")
                .permissions(std::os::unix::fs::PermissionsExt::from_mode(0o700))
                .tempdir_in("/tmp")
                .map_err(|_| "无法创建正文阅读会话")?;
            *session = Some(folder);
        }
        let path = session.as_ref().unwrap().path().join("pages.sock");
        let mut child = self.pages.lock().unwrap();
        if !matches!(child.as_mut().map(Child::try_wait), Some(Ok(None))) {
            *child = Some(
                command(app, "pages")?
                    .env("STN_PAGES", &path)
                    .stdout(Stdio::null())
                    .spawn()
                    .map_err(|_| "无法启动本地正文服务")?,
            );
        }
        Ok(path)
    }
    fn halt(slot: &Mutex<Option<Child>>) {
        if let Some(mut child) = slot.lock().unwrap().take() {
            drop(child.stdin.take());
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

fn command(app: &tauri::AppHandle, op: &str) -> Result<Command> {
    let dir = app_dir(app)?.join("Research");
    let py = dir.join("venv/bin/python");
    if !py.is_file() {
        return Err("研究环境未安装，请在项目目录执行 bash scripts/research.sh".into());
    }
    let script = app
        .path()
        .resource_dir()
        .map_err(|_| "无资源目录")?
        .join("Research/engine.py");
    #[cfg(debug_assertions)]
    let script = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../research/engine.py");
    let script = if op == "integrated" {
        script.with_file_name("integrated").join("service.py")
    } else {
        script
    };
    let mut cmd = Command::new(py);
    cmd.current_dir(&dir)
        .env(
            "DYLD_LIBRARY_PATH",
            dir.join("venv/lib/python3.12/site-packages/sklearn/.dylibs"),
        )
        .env("MLFLOW_DISABLE_AGENT_HINT", "1")
        .env("MLFLOW_ENABLE_TELEMETRY", "false")
        .args(["-IBu"])
        .arg(script)
        .arg(op)
        .stdin(Stdio::piped())
        .stderr(Stdio::null());
    Ok(cmd)
}

#[tauri::command]
pub async fn research(
    app: tauri::AppHandle,
    market: State<'_, Library>,
    collector: State<'_, Collector>,
    op: String,
    mut data: Value,
) -> Result<Value> {
    if op == "ollama_status" {
        return worker(|| Ok(Value::from(crate::ollama::status()))).await;
    }
    if op == "ollama_start" {
        return worker(|| Ok(Value::from(crate::ollama::start()))).await;
    }
    if matches!(op.as_str(), "stock_subscribe" | "macro_subscribe") {
        let message = subscription(&op, &data)?;
        let mut child = collector.calendar.lock().unwrap();
        let input = child
            .as_mut()
            .and_then(|p| p.stdin.as_mut())
            .ok_or("报价服务启动中")?;
        input.write_all(&message).map_err(|_| "报价服务暂时断开")?;
        return Ok(Value::Null);
    }
    if op == "stop" {
        Collector::halt(&collector.news);
        return Ok(Value::Null);
    }
    if op == "start" || op == "calendar_start" {
        let (slot, task) = if op == "start" {
            (&collector.news, "collect")
        } else {
            (&collector.calendar, "calendar")
        };
        let pages = if op == "start" {
            Some(collector.pages(&app)?)
        } else {
            None
        };
        let mut child = slot.lock().unwrap();
        if !matches!(child.as_mut().map(Child::try_wait), Some(Ok(None))) {
            let mut cmd = command(&app, task)?;
            if let Some(path) = pages {
                cmd.env("STN_PAGES", path);
            }
            let mut worker = cmd
                .stdout(if task == "calendar" {
                    Stdio::piped()
                } else {
                    Stdio::null()
                })
                .spawn()
                .map_err(|_| "采集进程启动失败")?;
            if let Some(out) = worker.stdout.take() {
                relay_quotes(app.clone(), out);
            }
            *child = Some(worker);
        }
        return Ok(Value::Null);
    }
    if op == "link" {
        let url = data["url"].as_str().ok_or("链接不可用")?;
        if !url.starts_with("https://") || url.len() > 4096 || url.contains(char::is_control) {
            return Err("仅支持 HTTPS 原文".into());
        }
    }
    if !matches!(
        op.as_str(),
        "article"
            | "link"
            | "reader"
            | "auto"
            | "ask"
            | "sec"
            | "excerpt"
            | "macro"
            | "market_sync"
            | "macro_board"
            | "macro_lab"
            | "integrated"
            | "earnings"
            | "insights"
            | "company_context"
            | "rank"
            | "graph"
            | "hot100"
            | "wire"
            | "feed"
            | "company_news"
    ) || !data.is_object()
    {
        return Err("未知研究任务".into());
    }
    let source = if op == "rank" {
        Some(current(market)?)
    } else if op == "integrated" {
        // Never accept caller-supplied Parquet paths.
        data["files"] = serde_json::json!({});
        let wants_files = match data["op"].as_str() {
            Some("news_intel") => false,
            Some("agent") => matches!(
                data["action"].as_str(),
                Some("tick" | "refresh" | "background")
            ),
            Some("desk") => matches!(
                data["action"].as_str(),
                Some("study" | "ask" | "sync" | "export" | "chatNext" | "chatApply")
            ),
            _ => true,
        };
        if !wants_files {
            None
        } else {
            current(market).ok().filter(|s| s.check().is_ok())
        }
    } else if op == "earnings"
        || (op == "macro_lab"
            && !matches!(
                data["section"].as_str(),
                Some("environment" | "macroEarnings")
            ))
    {
        data["files"] = serde_json::json!([]);
        data["calendar"] = serde_json::json!([]);
        current(market).ok().filter(|s| s.check().is_ok())
    } else {
        None
    };
    let mut cmd = command(&app, &op)?;
    if matches!(op.as_str(), "reader" | "article" | "feed") {
        cmd.env("STN_PAGES", collector.pages(&app)?);
    }
    worker(move || {
        if let Some(s) = &source {
            s.check()?;
            let mut files = s.lab_files();
            if op == "integrated" {
                if data["op"] != "agent" && data["op"] != "desk" {
                    files["minutes"] = serde_json::json!(s.minute_files().unwrap_or_default());
                }
                data["files"] = files;
            } else {
                data["files"] = files[if op == "macro_lab" { "all" } else { "split" }].take();
                if op == "earnings" || op == "macro_lab" {
                    data["calendar"] = files["calendar"].take();
                }
            }
        }
        let mut child = cmd
            .stdout(Stdio::piped())
            .spawn()
            .map_err(|_| "无法启动研究环境")?;
        let mut input = child.stdin.take().unwrap();
        let sent = input.write_all(data.to_string().as_bytes());
        drop(input);
        let out = child.wait_with_output().map_err(|_| "研究进程中断")?;
        if !out.status.success() || sent.is_err() {
            return Err("研究任务超时或中断，请重试".into());
        }
        if let Some(s) = source {
            s.check()?;
        }
        let mut reply: Value =
            serde_json::from_slice(&out.stdout).map_err(|_| "无法解析研究结果")?;
        if let Some(error) = reply["error"].as_str() {
            return Err(error.into());
        }
        Ok(reply["value"].take())
    })
    .await
}

// A hidden WKWebView can suspend JS timers indefinitely. The native loop
// shares the exact IPC command path, including the market-file allowlist.
// Never queue missed cycles after sleep. Python also locks across processes.
pub fn start_agent(app: tauri::AppHandle) {
    std::thread::spawn(move || {
        use std::time::Duration;
        std::thread::sleep(Duration::from_millis(2600));
        loop {
            let collector = app.state::<Collector>();
            if collector.stopping.load(Ordering::Acquire) {
                return;
            }
            if current(app.state::<Library>()).is_err() {
                std::thread::sleep(Duration::from_secs(10));
                continue;
            }
            let tick = tauri::async_runtime::block_on(research(
                app.clone(),
                app.state(),
                app.state(),
                "integrated".into(),
                serde_json::json!({"op":"agent","action":"tick"}),
            ));
            if tick.is_ok()
                && !collector.stopping.load(Ordering::Acquire)
                && !collector.reviewing.swap(true, Ordering::AcqRel)
            {
                let handle = app.clone();
                tauri::async_runtime::spawn(async move {
                    let c = handle.state::<Collector>();
                    let paused = !matches!(
                        c.news.lock().unwrap().as_mut().map(Child::try_wait),
                        Some(Ok(None))
                    );
                    if !c.stopping.load(Ordering::Acquire) {
                        let _ = research(
                            handle.clone(),
                            handle.state(),
                            handle.state(),
                            "integrated".into(),
                            serde_json::json!({"op":"agent","action":"background","newsPaused":paused}),
                        ).await;
                    }
                    c.reviewing.store(false, Ordering::Release);
                });
            }
            std::thread::sleep(Duration::from_secs(60));
        }
    });
}

#[cfg(test)]
mod quote_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn quote_bridge_rejects_other_events_and_logs() {
        assert!(quote_frame(b"not a quote").is_none());
        assert!(quote_frame(br#"{"channel":"other","payload":{}}"#).is_none());
        assert!(quote_frame(br#"{"channel":"stn:stock-quote","payload":true}"#).is_none());
        for channel in ["stn:stock-quote", "stn:macro-quote"] {
            let msg = json!({"channel":channel,"payload":{"at":3}});
            assert_eq!(
                quote_frame(&serde_json::to_vec(&msg).unwrap()),
                Some((channel, json!({"at":3})))
            );
        }
        assert!(quote_frame(&vec![b'a'; 262145]).is_none());
    }

    #[test]
    fn quote_subscriptions_are_small_and_typed() {
        let build = |v: Value| subscription("stock_subscribe", &v);
        assert!(build(json!({"id":"a","symbols":[]})).is_ok());
        assert!(build(json!({"id":"a","symbols":["ABC\nDEF"]})).is_err());
        assert!(build(json!({"id":"a\n","symbols":[]})).is_err());
        assert!(build(json!({"id":"a","symbols":vec!["SPY";129]})).is_err());
        let row = build(json!({"id":"s:1","symbols":["BRK.B","SPY"],"other":1})).unwrap();
        assert_eq!(row.last(), Some(&b'\n'));
        assert_eq!(
            serde_json::from_slice::<Value>(&row).unwrap(),
            json!({"op":"stock_subscribe","id":"s:1","symbols":["BRK.B","SPY"]})
        );
        assert_eq!(
            subscription("macro_subscribe", &json!({})).unwrap(),
            b"{\"op\":\"macro_subscribe\"}\n"
        );
    }
}
