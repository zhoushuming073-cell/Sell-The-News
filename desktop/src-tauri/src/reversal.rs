use crate::{app_dir, source::Result, worker};
use serde_json::Value;
use std::{
    io::{BufRead, BufReader, Write},
    process::{Child, ChildStdout, Command, Stdio},
    sync::Mutex,
};
use tauri::Manager;

// A private process per app, reachable only over inherited pipes. Cold-starting
// the numerical libraries for every drag and keystroke makes rapid labelling lag.
#[derive(Default)]
pub struct Studio(Mutex<Option<Reader>>);
struct Reader {
    child: Child,
    output: BufReader<ChildStdout>,
}
impl Reader {
    fn open(cmd: &mut Command) -> Result<Self> {
        let mut child = cmd
            .arg("--reader")
            .stderr(Stdio::null())
            .spawn()
            .map_err(|_| "无法打开反转工作区，请检查安装包")?;
        let output = BufReader::new(child.stdout.take().ok_or("无法读取本地模型输出")?);
        Ok(Self { child, output })
    }
    fn send(&mut self, data: &Value) -> Result<Value> {
        let input = self.child.stdin.as_mut().ok_or("反转工作区已关闭")?;
        writeln!(input, "{data}").map_err(|_| "反转连接中断，请重新读取当前卡片")?;
        let mut line = String::new();
        self.output
            .read_line(&mut line)
            .map_err(|_| "无法读取模型回复")?;
        serde_json::from_str(&line).map_err(|_| "模型连接已断开，请重新读取当前卡片".to_string())
    }
}
impl Drop for Reader {
    fn drop(&mut self) {
        self.child.stdin.take();
        let _ = self.child.wait();
    }
}
fn response(value: Value) -> Result<Value> {
    if let Some(err) = value.get("error").and_then(Value::as_str) {
        if value.get("running").is_none() {
            return Err(err.to_owned());
        }
    }
    Ok(value)
}

#[tauri::command]
pub async fn reversal(app: tauri::AppHandle, data: Value) -> Result<Value> {
    if data.get("version").and_then(Value::as_u64) != Some(7) {
        return Err("反转研究协议不兼容，请重新打开客户端".into());
    }
    let op = data.get("op").and_then(Value::as_str).unwrap_or("");
    if op == "native_test"
        && app.config().identifier == "com.sellthenews.channels.reversalpreview"
        && std::env::var_os("STN_REVERSAL_CHECK").is_some()
    {
        let phase = data["phase"].as_u64().unwrap_or(99);
        eprintln!("REVERSAL_NATIVE_TEST={phase} {}", data["detail"]);
        app.exit(if phase == 0 { 0 } else { 1 });
        return Ok(Value::Null);
    }
    if !matches!(
        op,
        "info"
            | "card"
            | "save"
            | "undo"
            | "board"
            | "reveal"
            | "rounds"
            | "history"
            | "progress"
            | "cancel"
            | "tick"
            | "refresh"
            | "train"
            | "tag"
            | "center"
            | "switch"
            | "auto"
            | "audit"
            | "records"
            | "backup"
    ) {
        return Err("不支持的反转请求".into());
    }
    let base = app_dir(&app)?;
    let interactive = !matches!(op, "tick" | "refresh" | "train");
    let resources = app.path().resource_dir().map_err(|_| "找不到程序资源")?;
    let bundled = resources.join("Backtest/runtime/bin/python3.13");
    // The reader and preference learner use the app's embedded Python. Only
    // regenerating the daily score dictionary also requires the frozen estimators.
    let research = app
        .path()
        .home_dir()
        .map_err(|_| "找不到用户目录")?
        .join("Library/Application Support/com.sellthenews.desktop/Research/venv");
    let python = if bundled.is_file() && !matches!(op, "tick" | "refresh") {
        bundled
    } else {
        research.join("bin/python")
    };
    #[cfg(debug_assertions)]
    let file = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../channels/worker.py");
    #[cfg(not(debug_assertions))]
    let file = app
        .path()
        .resource_dir()
        .map_err(|_| "无法读取通道模型")?
        .join("channels/worker.py");
    worker(move || {
        if !file.is_file() {
            return Err("通道模型组件缺失，请检查安装包".into());
        }
        let mut cmd = Command::new(&python);
        if python.starts_with(&research) {
            cmd.env(
                "DYLD_LIBRARY_PATH",
                research.join("lib/python3.12/site-packages/sklearn/.dylibs"),
            );
        }
        cmd.current_dir(&base);
        cmd.arg("-IBu")
            .arg(&file)
            .env("STN_CHANNEL_BASE", &base)
            .env("OMP_NUM_THREADS", "1")
            .env("OPENBLAS_NUM_THREADS", "1")
            .env("VECLIB_MAXIMUM_THREADS", "1")
            .env("MKL_NUM_THREADS", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        if interactive {
            let studio = app.state::<Studio>();
            let mut slot = studio
                .0
                .lock()
                .map_err(|_| "反转工作区已中断，请重启应用")?;
            if let Some(reader) = slot.as_mut() {
                if !matches!(reader.child.try_wait(), Ok(None)) {
                    *slot = None;
                }
            }
            if slot.is_none() {
                *slot = Some(Reader::open(&mut cmd)?);
            }
            let result = slot.as_mut().ok_or("无法打开本地模型")?.send(&data);
            // Never replay a write on an uncertain connection. A later operation
            // starts a fresh reader and re-reads the revision from SQLite.
            if result.is_err() {
                *slot = None;
            }
            return response(result?);
        }
        let mut child = cmd
            .spawn()
            .map_err(|_| "无法启动通道模型，请检查本机研究 Python 环境")?;
        child
            .stdin
            .take()
            .ok_or("启动失败")?
            .write_all(data.to_string().as_bytes())
            .map_err(|_| "通道研究请求发送失败")?;
        let out = child.wait_with_output().map_err(|_| "通道工作进程中断")?;
        let response: Value = serde_json::from_slice(&out.stdout).map_err(|_| {
            let last = String::from_utf8_lossy(&out.stderr);
            format!(
                "通道任务中断 · {}",
                last.lines()
                    .last()
                    .unwrap_or("请检查本地环境")
                    .chars()
                    .take(180)
                    .collect::<String>()
            )
        })?;
        self::response(response)
    })
    .await
}
