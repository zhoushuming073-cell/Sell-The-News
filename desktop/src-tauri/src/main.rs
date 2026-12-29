mod workbench;
mod lab;
mod market;
mod source;
#[cfg(test)]
mod tests;
use market::{Audit, Bar, Period, Quote};
use source::{Catalog, Dataset, Result, Source};
use std::{fs, path::PathBuf, sync::Mutex};
use tauri::{Manager, State};

#[derive(Default)]
struct Library(Mutex<Option<Source>>);
fn app_dir(app: &tauri::AppHandle) -> Result<PathBuf> {
    let dir = app.path().app_data_dir().map_err(|_| "找不到应用目录")?;
    fs::create_dir_all(&dir).map_err(|_| "不能创建设置目录")?;
    Ok(dir)
}
fn save(dir: PathBuf, key: &str, bytes: &[u8]) -> Result<()> {
    let tmp = dir.join(format!("{key}.tmp"));
    fs::write(&tmp, bytes)
        .and_then(|_| fs::rename(tmp, dir.join(key)))
        .map_err(|_| "无法保存设置".into())
}
#[tauri::command]
fn preferences(
    app: tauri::AppHandle,
    settings: Option<serde_json::Value>,
) -> Result<serde_json::Value> {
    let dir = app_dir(&app)?;
    if let Some(v) = settings {
        save(dir, "settings.json", v.to_string().as_bytes())?;
        Ok(serde_json::Value::Null)
    } else {
        match fs::read(dir.join("settings.json")) {
            Ok(b) => serde_json::from_slice(&b).map_err(|_| "设置文件损坏".into()),
            Err(_) => Ok(serde_json::Value::Null),
        }
    }
}
async fn worker<T: Send + 'static>(f: impl FnOnce() -> Result<T> + Send + 'static) -> Result<T> {
    tauri::async_runtime::spawn_blocking(f)
        .await
        .map_err(|_| "后台读取中断，请刷新".to_string())?
}
#[tauri::command]
async fn connect(
    app: tauri::AppHandle,
    state: State<'_, Library>,
    choose: bool,
) -> Result<Option<Catalog>> {
    let dir = app_dir(&app)?;
    let saved = fs::read_to_string(dir.join("source"))
        .ok()
        .map(PathBuf::from);
    let default = app
        .path()
        .home_dir()
        .map_err(|_| "无法解析用户目录")?
        .join("QuantData/US_Equities");
    let mut path = saved.unwrap_or(default);
    if choose {
        let Some(folder) = rfd::AsyncFileDialog::new()
            .set_title("选择已发布的行情目录")
            .set_directory(&path)
            .pick_folder()
            .await
        else {
            return Ok(None);
        };
        path = folder.path().to_owned();
    }
    let (source, catalog) = worker(move || {
        let src = Source::locate(&path)?;
        let catalog = src.catalog()?;
        Ok((src, catalog))
    })
    .await?;
    let mut guard = state.0.lock().unwrap();
    save(dir, "source", catalog.path.as_bytes())?;
    *guard = Some(source);
    Ok(Some(catalog))
}
fn current(state: State<'_, Library>) -> Result<Source> {
    state
        .0
        .lock()
        .unwrap()
        .clone()
        .ok_or("请先选择行情目录".into())
}
#[tauri::command]
fn reveal(state: State<'_, Library>) -> Result<()> {
    let src = current(state)?;
    src.check()?;
    std::process::Command::new("/usr/bin/open")
        .arg(src.root)
        .spawn()
        .map_err(|_| "无法打开目录")?;
    Ok(())
}
async fn read<T: Send + 'static>(
    state: State<'_, Library>,
    mode: String,
    f: impl FnOnce(&Dataset) -> Result<T> + Send + 'static,
) -> Result<T> {
    let src = current(state)?;
    worker(move || {
        src.check()?;
        let result = f(src.dataset(&mode)?);
        src.check()?;
        result
    })
    .await
}
#[tauri::command]
async fn bars(
    state: State<'_, Library>,
    mode: String,
    symbol: String,
    period: Period,
    until: String,
    before: Option<String>,
    limit: usize,
) -> Result<Vec<Bar>> {
    read(state, mode, move |d| {
        d.bars(&symbol, period, &until, before.as_deref(), limit)
    })
    .await
}
#[tauri::command]
async fn quotes(
    state: State<'_, Library>,
    mode: String,
    symbols: Vec<String>,
    until: String,
) -> Result<Vec<Quote>> {
    read(state, mode, move |d| d.quotes(&symbols, &until)).await
}
#[tauri::command]
async fn step(
    state: State<'_, Library>,
    mode: String,
    symbol: String,
    period: Period,
    at: String,
    forward: bool,
) -> Result<String> {
    read(state, mode, move |d| d.step(&symbol, period, &at, forward)).await
}
#[tauri::command]
async fn audit(state: State<'_, Library>, mode: String) -> Result<Audit> {
    read(state, mode, Dataset::audit).await
}
fn main() {
    tauri::Builder::default()
        .manage(Library::default())
        .manage(workbench::Workbench::default())
        .manage(lab::Lab::default())
        .invoke_handler(tauri::generate_handler![
            lab::lab,
            workbench::research,
            preferences,
            connect,
            reveal,
            bars,
            quotes,
            step,
            audit
        ])
        .build(tauri::generate_context!())
        .expect("启动失败")
        .run(|app, event| {
            if matches!(event, tauri::RunEvent::Exit) {
                app.state::<workbench::Workbench>().stop();
                app.state::<lab::Lab>().stop()
            }
        });
}
