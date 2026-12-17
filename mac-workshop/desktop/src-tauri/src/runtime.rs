use serde_json::Value;
use std::{
    env,
    fs::{self, OpenOptions},
    io::Write,
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::Mutex,
    thread,
    time::{Duration, Instant, SystemTime},
};
use tauri::Url;

pub const PORT: u16 = if cfg!(feature = "integration-test") {
    17873
} else {
    17865
};
pub fn origin() -> String {
    format!("http://127.0.0.1:{PORT}")
}
pub fn local(url: &Url) -> bool {
    url.scheme() == "http"
        && url.host_str() == Some("127.0.0.1")
        && url.port() == Some(PORT)
        && url.username().is_empty()
        && url.password().is_none()
}
pub fn download_origin(url: &Url) -> bool {
    if url.scheme() == "blob" {
        return Url::parse(url.path()).is_ok_and(|inner| local(&inner));
    }
    local(url)
}

pub struct Runtime {
    pub studio: PathBuf,
    pub log: PathBuf,
    process: Mutex<Option<Child>>,
    agent: ureq::Agent,
}
fn lsof(args: &[&str]) -> Result<String, String> {
    let output = Command::new("/usr/sbin/lsof")
        .args(["-nP", "-a"])
        .args(args)
        .output()
        .map_err(|e| e.to_string())?;
    if !output.status.success() && output.status.code() != Some(1) {
        return Err("Could not check the local service.".into());
    }
    Ok(String::from_utf8_lossy(&output.stdout).to_string())
}
fn listener() -> Result<Option<u32>, String> {
    let result = lsof(&[&format!("-iTCP@127.0.0.1:{PORT}"), "-sTCP:LISTEN", "-t"])?;
    Ok(result.lines().find_map(|s| s.parse::<u32>().ok()))
}
pub fn home() -> PathBuf {
    dirs::home_dir()
        .expect("No macOS home directory")
        .join(".local/share/trellis-workshop")
}
pub fn downloads() -> PathBuf {
    #[cfg(feature = "integration-test")]
    return test_dir().join("downloads");
    #[cfg(not(feature = "integration-test"))]
    dirs::download_dir().unwrap_or_else(|| dirs::home_dir().unwrap().join("Downloads"))
}
#[cfg(feature = "integration-test")]
pub fn test_dir() -> PathBuf {
    let p = PathBuf::from(
        env::var_os("TRELLIS_WORKSHOP_QA").expect("Use the desktop smoke test runner"),
    );
    assert!(p.is_absolute() && p.join(".isolated").is_file());
    p
}

impl Runtime {
    pub fn new() -> Self {
        let studio = home().join("studio");
        #[cfg(not(feature = "integration-test"))]
        let log = home().join("macos/workshop.log");
        #[cfg(feature = "integration-test")]
        let log = test_dir().join("desktop.log");
        Self {
            studio,
            log,
            process: Mutex::new(None),
            agent: ureq::AgentBuilder::new()
                // Startup and quit can be minutes apart, past uvicorn's keep-alive timeout.
                .max_idle_connections(0)
                .redirects(0)
                .timeout(Duration::from_secs(4))
                .build(),
        }
    }
    fn http(&self, method: &str, route: &str) -> Result<Value, String> {
        self.agent
            .request(method, &format!("{}/api/{route}", origin()))
            .call()
            .map_err(|e| match e {
                ureq::Error::Status(409, _) => {
                    "A task is still running. Let it finish before quitting Workshop.".to_string()
                }
                _ => format!("The local service did not respond: {e}"),
            })?
            .into_json::<Value>()
            .map_err(|e| e.to_string())
    }
    pub fn note(&self, message: &str) {
        if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(&self.log) {
            let _ = writeln!(file, "[Workshop] {message}");
        }
    }
    fn spawn(&self) -> Result<Child, String> {
        let python = self.studio.join(".venv/bin/python");
        if !python.is_file() || !self.studio.join("app.py").is_file() {
            return Err(format!(
                "Workshop's local runtime was not found in {}.",
                self.studio.display()
            ));
        }
        let _ = fs::create_dir_all(self.log.parent().unwrap());
        if self.log.metadata().is_ok_and(|m| m.len() > 5_000_000) {
            let _ = fs::rename(&self.log, self.log.with_extension("previous.log"));
        }
        let file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&self.log)
            .map_err(|e| e.to_string())?;
        self.note(&format!(
            "Starting Tauri release {} at {:?}",
            env!("CARGO_PKG_VERSION"),
            SystemTime::now()
        ));
        let mut command = Command::new(python);
        command
            .current_dir(&self.studio)
            .args(["-B", "-u", "app.py"])
            .env("TRELLIS_PORT", PORT.to_string())
            .env("TRELLIS_DESKTOP", "tauri")
            .env(
                "TRELLIS_BLENDER",
                "/Applications/Blender.app/Contents/MacOS/Blender",
            )
            .env(
                "PATH",
                "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            )
            .env("PYTHONNOUSERSITE", "1")
            .env_remove("PYTHONPATH")
            .env_remove("PYTHONHOME")
            .env_remove("TRELLIS_PREVIEW_BROWSER")
            .stdin(Stdio::null())
            .stdout(file.try_clone().map_err(|e| e.to_string())?)
            .stderr(file);
        #[cfg(feature = "integration-test")]
        for (key, folder) in [
            ("OUTPUT_DIR", "output"),
            ("TRASH_DIR", "trash"),
            ("EXPORT_DIR", "exports"),
            ("STATE_DIR", "state"),
            ("PROFILES_FILE", "profiles.json"),
        ] {
            command.env(format!("TRELLIS_{key}"), test_dir().join(folder));
        }
        command
            .spawn()
            .map_err(|e| format!("Could not start the Workshop service: {e}"))
    }

    pub fn connect(&self) -> Result<(), String> {
        let mut current = self.process.lock().unwrap();
        if let Some(child) = current.as_mut() {
            if child.try_wait().map_err(|e| e.to_string())?.is_some() {
                *current = None;
            }
        }
        let expected = if let Some(child) = current.as_ref() {
            child.id()
        } else if let Some(pid) = listener()? {
            if cfg!(feature = "integration-test") {
                return Err("The isolated test port is already in use.".into());
            }
            let cwd = lsof(&["-p", &pid.to_string(), "-d", "cwd", "-Fn"])?;
            let project = fs::canonicalize(&self.studio).map_err(|e| e.to_string())?;
            if !cwd.lines().any(|line| {
                line.strip_prefix('n')
                    .is_some_and(|p| Path::new(p) == project)
            }) {
                return Err(format!(
                    "Port {PORT} belongs to another application. Close that application and retry."
                ));
            }
            self.note(
                "Connecting to an independently started Workshop. It will be left running on quit.",
            );
            pid
        } else {
            let child = self.spawn()?;
            let pid = child.id();
            *current = Some(child);
            pid
        };
        drop(current);
        let deadline = Instant::now() + Duration::from_secs(90);
        while Instant::now() < deadline {
            {
                let mut slot = self.process.lock().unwrap();
                if let Some(child) = slot.as_mut() {
                    if child.try_wait().map_err(|e| e.to_string())?.is_some() {
                        *slot = None;
                        return Err("The Workshop service stopped during startup. Check the log for details.".into());
                    }
                }
            }
            if let Ok(status) = self.http("GET", "status") {
                if status["local"] == true
                    && status["edition"] == "desktop"
                    && status["studio_version"].is_string()
                    && listener()? == Some(expected)
                {
                    self.note("Local service connected. Opening the desktop workspace.");
                    return Ok(());
                }
                return Err("The process on the local port does not match Workshop.".into());
            }
            thread::sleep(Duration::from_millis(330));
        }
        Err("The service is taking longer than expected. Check the log or retry.".into())
    }

    pub fn shutdown(&self) -> Result<(), String> {
        let mut current = self.process.lock().unwrap();
        let Some(child) = current.as_mut() else {
            return Ok(());
        };
        if child.try_wait().map_err(|e| e.to_string())?.is_some() {
            return Ok(());
        }
        if listener()? != Some(child.id()) {
            // A just-started or unresponsive worker must not be killed mid-job.
            return Err("Workshop is still starting. Wait a moment and try again.".into());
        }
        let queue = self.http("GET", "queue")?;
        if queue["items"]
            .as_array()
            .ok_or("Could not check the job queue.")?
            .iter()
            .any(|j| {
                j["state"] == "running"
                    || (j["state"] == "queued" && j["cancelled"] != true && queue["paused"] != true)
            })
        {
            return Err(
                "Wait for the current tasks to finish or pause the queue before quitting.".into(),
            );
        }
        if self.http("POST", "shutdown?idle_only=true")?["ok"] != true {
            return Err("Workshop could not confirm an idle shutdown.".into());
        }
        for _ in 0..140 {
            if child.try_wait().map_err(|e| e.to_string())?.is_some() {
                *current = None;
                self.note("Idle service stopped.");
                return Ok(());
            }
            thread::sleep(Duration::from_millis(100));
        }
        Err("The service is still stopping. Please try again in a moment.".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn enforce_origin() {
        let url = |value: &str| Url::parse(value).unwrap();
        assert!(local(&url(&origin())));
        assert!(download_origin(&url(&format!("blob:{}/id", origin()))));
        for sample in [
            "https://example.org",
            "file:///tmp/test",
            "http://127.0.0.1:17864/",
            "blob:http://localhost:9999/x",
            "http://127.0.0.1:17865@example.com",
        ] {
            assert!(!download_origin(&url(sample)));
        }
    }
}
