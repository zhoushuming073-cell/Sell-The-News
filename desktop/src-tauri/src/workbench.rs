//! Trusted, short-lived research worker. It never receives strategies or opens Lab's database.
use crate::{app_dir, current, source::Result, worker, Library};
use serde_json::{json, Value};
use std::{
    io::{Read, Write},
    process::{Child, Command, Stdio},
    sync::{Arc, Mutex},
};
use tauri::{Manager, State};

#[derive(Default, Clone)]
pub struct Workbench(Arc<Mutex<Option<Child>>>);
impl Workbench {
    pub fn stop(&self) {
        if let Some(c) = self.0.lock().unwrap().as_mut() {
            let _ = c.kill();
        }
    }
}

#[tauri::command]
pub async fn research(
    app: tauri::AppHandle,
    library: State<'_, Library>,
    state: State<'_, Workbench>,
    input: Value,
) -> Result<Value> {
    let role = input["op"].as_str().ok_or("研究指令无效")?;
    let service = state.inner().clone();
    if role == "cancel" {
        service.stop();
        return Ok(Value::Null);
    }
    if !matches!(
        role,
        "preview" | "view" | "original" | "train" | "ai" | "macro" | "edge" | "models" | "sec"
            | "valuation" | "regime" | "industry" | "daily" | "news" | "estimates"
    ) {
        return Err("未注册的研究请求".into());
    }
    let minutes = matches!(role, "regime" | "daily");
    let source = if role == "train" {
        Some(current(library)?)
    } else if minutes || role == "valuation" {
        current(library).ok()
    } else {
        None
    };
    let root = app_dir(&app)?.join("Research");
    let script = app
        .path()
        .resource_dir()
        .map_err(|_| "无法读取应用资源")?
        .join("Research/service.py");
    #[cfg(debug_assertions)]
    let script = if script.is_file() {
        script
    } else {
        std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../research/service.py")
    };
    worker(move || {
        let py = root.join("venv/bin/python");
        if !py.is_file() {
            return Err(
                "请在 desktop 目录执行 bash scripts/install-research.sh，现有行情及回测不受影响"
                    .into(),
            );
        }
        if !script.is_file() {
            return Err("缺少研究模块资源，请重新构建应用".into());
        }
        let files = if let Some(src) = &source {
            src.check()?;
            let mut paths = src.lab_files();
            if minutes {
                paths["minutes"] = json!(src.minute_files()?);
            }
            paths
        } else {
            Value::Null
        };
        let bytes =
            serde_json::to_vec(&json!({"input":input,"files":files})).map_err(|_| "无效参数")?;
        if bytes.len() > 4_000_000 {
            return Err("请求过大，请缩短原文".into());
        }
        let (mut stdin, mut stdout) = {
            let mut pending = service.0.lock().unwrap();
            if pending.is_some() {
                return Err("已有研究任务正在运行".into());
            }
            let mut c = Command::new(py)
                .arg("-IB")
                .arg(script)
                .arg(&root)
                .current_dir(&root)
                .env_remove("FRED_API_KEY")
                .env("OMP_NUM_THREADS", "2")
                .env("MLFLOW_DISABLE_TELEMETRY", "true")
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::null())
                .spawn()
                .map_err(|_| "无法启动研究服务，请检查独立环境")?;
            let streams = (c.stdin.take().unwrap(), c.stdout.take().unwrap());
            *pending = Some(c);
            streams
        };
        let written = stdin.write_all(&bytes);
        drop(stdin);
        let mut buf = Vec::new();
        let read = stdout.read_to_end(&mut buf);
        let mut c = service.0.lock().unwrap().take().ok_or("任务已停止")?;
        if read.is_err() {
            let _ = c.kill();
        }
        if !c.wait().is_ok_and(|x| x.success()) || written.is_err() || read.is_err() {
            return Err("任务取消或研究环境异常退出，请检查独立依赖".into());
        }
        if let Some(src) = source {
            src.check()?;
        }
        let v: Value = serde_json::from_slice(&buf).map_err(|_| "研究服务返回格式异常")?;
        if v["ok"] != true {
            return Err(v["error"].as_str().unwrap_or("研究任务失败").to_string());
        }
        Ok(v["data"].clone())
    })
    .await
}
