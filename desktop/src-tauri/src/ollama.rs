//! Start the installed macOS app once per launch. Ollama owns its own lifetime.
use std::{
    process::{Command, Stdio},
    sync::Mutex,
    thread,
    time::Duration,
};

static START: Mutex<()> = Mutex::new(());
const ENDPOINT: &str = "http://127.0.0.1:11434/api/version";

fn ready() -> bool {
    // The system curl has a total timeout. Ignore user curl configuration and proxies.
    Command::new("/usr/bin/curl")
        .args([
            "-q",
            "-fs",
            "--noproxy",
            "*",
            "--max-time",
            "1",
            "--max-filesize",
            "4096",
            ENDPOINT,
        ])
        .output()
        .ok()
        .filter(|r| r.status.success())
        .and_then(|r| serde_json::from_slice::<serde_json::Value>(&r.stdout).ok())
        .is_some_and(|v| v["version"].as_str().is_some_and(|s| !s.is_empty()))
}

fn launch_hidden() -> bool {
    Command::new("/usr/bin/open")
        .args(["-g", "-j", "-a", "Ollama", "--args", "hidden"])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .is_ok_and(|r| r.success())
}

fn ensure(mut check: impl FnMut() -> bool, launch: impl FnOnce() -> bool, wait: impl Fn()) -> bool {
    if check() {
        return true;
    }
    if !launch() {
        return false;
    }
    for _ in 0..24 {
        wait();
        if check() {
            return true;
        }
    }
    false
}

pub fn start() -> bool {
    let _guard = START.lock().unwrap_or_else(|e| e.into_inner());
    ensure(ready, launch_hidden, || {
        thread::sleep(Duration::from_millis(500))
    })
}

// Checking readiness must never relaunch an app the user quit during the session.
pub fn status() -> &'static str {
    if START.try_lock().is_err() {
        "starting"
    } else if ready() {
        "online"
    } else {
        "offline"
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn existing_service_is_untouched() {
        assert!(ensure(
            || true,
            || panic!("unexpected launch"),
            || panic!("unexpected wait")
        ));
    }

    #[test]
    fn cold_start_waits_for_api() {
        let mut checks = 0;
        let mut launches = 0;
        assert!(ensure(
            || {
                checks += 1;
                checks == 4
            },
            || {
                launches += 1;
                true
            },
            || {}
        ));
        assert_eq!(launches, 1);
    }

    #[test]
    fn missing_or_stalled_app_returns_offline() {
        assert!(!ensure(|| false, || false, || panic!("unexpected wait")));
        assert!(!ensure(|| false, || true, || {}));
    }
}
