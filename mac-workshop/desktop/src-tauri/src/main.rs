mod runtime;
use runtime::{download_origin, downloads, local, origin, Runtime};
use std::{
    collections::HashMap,
    path::{Path, PathBuf},
    process::Command,
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
    thread,
};
use tauri::{
    menu::{Menu, MenuItem, MenuItemKind, PredefinedMenuItem, Submenu},
    webview::{Color, DownloadEvent, NewWindowResponse, PageLoadEvent},
    AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder,
    WindowEvent,
};
const TITLE: &str = "TRELLIS Workshop";

#[derive(Default)]
struct State {
    connecting: AtomicBool,
    quitting: AtomicBool,
    approved: AtomicBool,
    downloads: Mutex<HashMap<String, Vec<PathBuf>>>,
}
fn literal(s: &str) -> String {
    serde_json::to_string(s).unwrap()
}
fn feedback(app: &AppHandle, message: &str) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.eval(format!("window.workshopNotice?.({})", literal(message)));
    }
}
fn focus_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

fn request_exit(app: &AppHandle) {
    let state = app.state::<State>();
    if state.quitting.swap(true, Ordering::SeqCst) {
        return;
    }
    let app = app.clone();
    thread::spawn(move || {
        let state = app.state::<State>();
        let response = if !state.downloads.lock().unwrap().is_empty() {
            Err("Please let the current download finish before quitting.".into())
        } else {
            app.state::<Runtime>().shutdown()
        };
        match response {
            Ok(()) => {
                state.approved.store(true, Ordering::SeqCst);
                app.exit(0);
            }
            Err(message) => {
                state.quitting.store(false, Ordering::SeqCst);
                focus_main(&app);
                app.state::<Runtime>().note(&message);
                if cfg!(feature = "integration-test") {
                    feedback(&app, &message);
                    return;
                }
                let _ = app.run_on_main_thread(move || {
                    rfd::MessageDialog::new()
                        .set_title(TITLE)
                        .set_description(message)
                        .show();
                });
            }
        }
    });
}
fn connect(app: &AppHandle) {
    if app.state::<State>().connecting.swap(true, Ordering::SeqCst) {
        return;
    }
    let app = app.clone();
    thread::spawn(move || {
        let backend = app.state::<Runtime>();
        let state = app.state::<State>();
        let response = backend.connect();
        state.connecting.store(false, Ordering::SeqCst);
        if state.quitting.load(Ordering::SeqCst) {
            return;
        }
        if let Some(w) = app.get_webview_window("main") {
            match response {
                Ok(()) => {
                    if let Err(e) = w.navigate(Url::parse(&origin()).unwrap()) {
                        backend.note(&format!("Navigation failed: {e}"));
                        let _ = w.eval("window.failed?.('Could not display the workspace.')");
                    }
                }
                Err(message) => {
                    backend.note(&message);
                    let _ = w.eval(format!(
                        "window.failed?.({}); window.workshopNotice?.({})",
                        literal(&message),
                        literal(&message)
                    ));
                }
            }
        }
    });
}

fn external(url: &Url) {
    if matches!(url.scheme(), "http" | "https") && !local(url) && url.host_str().is_some() {
        let _ = Command::new("/usr/bin/open").arg(url.as_str()).spawn();
    }
}
fn open_document(app: &AppHandle, url: Url) {
    if !local(&url) {
        return;
    }
    let app = app.clone();
    thread::spawn(move || {
        if let Some(w) = app.get_webview_window("guide") {
            let _ = w.navigate(url);
            let _ = w.show();
            let _ = w.set_focus();
            return;
        }
        let result = WebviewWindowBuilder::new(&app, "guide", WebviewUrl::External(url))
            .title("Workshop Guide")
            .inner_size(960., 780.)
            .min_inner_size(700., 540.)
            .theme(Some(tauri::Theme::Dark))
            .prevent_overflow()
            .center()
            .on_navigation(|url| local(url))
            .on_new_window(|url, _| {
                external(&url);
                NewWindowResponse::Deny
            })
            .build();
        if let Err(e) = result {
            app.state::<Runtime>()
                .note(&format!("Guide window failed: {e}"));
        }
    });
}

fn action(app: &AppHandle, key: &str) {
    match key {
        "retry" => connect(app),
        "quit-workshop" => request_exit(app),
        "show-log" | "show-downloads" | "show-library" => {
            let mut command = Command::new("/usr/bin/open");
            match key {
                "show-log" => {
                    command.arg("-R").arg(&app.state::<Runtime>().log);
                }
                "show-downloads" => {
                    command.arg(downloads());
                }
                _ => {
                    command.arg(app.state::<Runtime>().studio.join("outputs"));
                }
            }
            let _ = command.spawn();
        }
        "guide" | "api-guide" => {
            let path = if key == "guide" {
                "/web/studio-guide.html"
            } else {
                "/developers"
            };
            open_document(app, Url::parse(&format!("{}{path}", origin())).unwrap());
        }
        "generator" | "import" | "export" | "collection" | "topology" | "animate" | "fit"
        | "wireframe" => {
            if let Some(w) = app.get_webview_window("main") {
                focus_main(app);
                let _ = w.eval(format!("window.workshopAction?.({})", literal(key)));
            }
        }
        _ => {}
    }
}

fn get_menu(app: &AppHandle) -> tauri::Result<Menu<tauri::Wry>> {
    let menu = Menu::default(app)?;
    let item =
        |id: &str, title: &str, key: Option<&str>| MenuItem::with_id(app, id, title, true, key);
    for (index, entry) in menu.items()?.into_iter().enumerate() {
        if let MenuItemKind::Submenu(sub) = entry {
            // AppKit's standard Quit sends terminate: directly, bypassing our idle check.
            if index == 0 {
                let items = sub.items()?;
                if matches!(items.last(), Some(MenuItemKind::Predefined(_))) {
                    sub.remove_at(items.len() - 1)?;
                    sub.append(&item(
                        "quit-workshop",
                        "Quit TRELLIS Workshop",
                        Some("Cmd+Q"),
                    )?)?;
                }
            }
            match sub.text()?.as_str() {
                "File" => sub.insert_items(
                    &[
                        &item("generator", "Image to 3D…", Some("Cmd+N"))?,
                        &item("import", "Import Model…", Some("Cmd+O"))?,
                        &item("export", "Export Model…", Some("Cmd+Shift+E"))?,
                        &PredefinedMenuItem::separator(app)?,
                        &item("show-downloads", "Show Downloads", Some("Cmd+Shift+D"))?,
                        &item("show-library", "Show Model Files", None)?,
                        &PredefinedMenuItem::separator(app)?,
                    ],
                    0,
                )?,
                "Help" => sub.append_items(&[
                    &item("guide", "Workshop User Guide", None)?,
                    &item("api-guide", "API and MCP Guide", None)?,
                    &PredefinedMenuItem::separator(app)?,
                    &item("show-log", "Show Workshop Log in Finder", None)?,
                ])?,
                _ => {}
            }
        }
    }
    let tools = Submenu::with_items(
        app,
        "Model",
        true,
        &[
            &item("collection", "Collection", Some("Cmd+1"))?,
            &item("topology", "ReQuad…", Some("Cmd+2"))?,
            &item("animate", "Animate", Some("Cmd+3"))?,
            &PredefinedMenuItem::separator(app)?,
            &item("fit", "Frame Model", Some("Cmd+Shift+F"))?,
            &item("wireframe", "Toggle Wireframe", Some("Cmd+Shift+W"))?,
        ],
    )?;
    menu.insert(&tools, 3)?;
    Ok(menu)
}

fn available_path(
    dir: &Path,
    suggested: &Path,
    used: &HashMap<String, Vec<PathBuf>>,
) -> Option<PathBuf> {
    let name = suggested.file_name()?.to_str()?;
    if name.is_empty() || name.starts_with('.') || name.contains(['/', ':', '\\']) {
        return None;
    }
    let base = Path::new(name);
    let ext = base.extension()?.to_str()?;
    if ![
        "zip", "blend", "glb", "gltf", "fbx", "obj", "mtl", "ply", "stl", "bin", "txt", "csv",
        "json", "png", "jpg", "jpeg", "webp", "webm", "mp4", "raw", "svg", "gif", "exr", "hdr",
        "tga", "tif", "tiff", "tar", "gz", "usdz",
    ]
    .contains(&ext.to_lowercase().as_str())
    {
        return None;
    }
    let stem = base.file_stem()?.to_str()?;
    for n in 0..10000 {
        let dest = if n == 0 {
            dir.join(name)
        } else {
            dir.join(format!("{stem} ({n}).{ext}"))
        };
        if dest.symlink_metadata().is_err() && !used.values().flatten().any(|d| *d == dest) {
            return Some(dest);
        }
    }
    None
}
fn transfer(webview: tauri::Webview, event: DownloadEvent<'_>) -> bool {
    let app = webview.app_handle();
    let state = app.state::<State>();
    match event {
        DownloadEvent::Requested { url, destination } => {
            if !download_origin(&url) || state.quitting.load(Ordering::SeqCst) {
                return false;
            }
            let dir = downloads();
            if std::fs::create_dir_all(&dir).is_err() {
                feedback(app, "Cannot access Downloads.");
                return false;
            }
            let mut files = state.downloads.lock().unwrap();
            let Some(dest) = available_path(&dir, destination, &files) else {
                drop(files);
                feedback(
                    app,
                    "Unsupported download name. Try exporting a Blender or GLB package.",
                );
                return false;
            };
            *destination = dest.clone();
            files.entry(url.to_string()).or_default().push(dest);
            drop(files);
            app.state::<Runtime>().note("Saving a Workshop download.");
        }
        DownloadEvent::Finished { url, success, .. } => {
            let mut files = state.downloads.lock().unwrap();
            let mut name = String::new();
            if let Some(paths) = files.get_mut(url.as_str()) {
                if !paths.is_empty() {
                    name = paths
                        .remove(0)
                        .file_name()
                        .unwrap_or_default()
                        .to_string_lossy()
                        .to_string();
                }
                if paths.is_empty() {
                    files.remove(url.as_str());
                }
            }
            drop(files);
            app.state::<Runtime>().note(if success {
                "Download complete."
            } else {
                "Download failed."
            });
            if success {
                feedback(app, &format!("Saved to Downloads · {name}"))
            } else {
                feedback(
                    app,
                    "Download failed. Check free space and access to Downloads.",
                )
            }
        }
        _ => {}
    }
    true
}

fn build_window(app: &AppHandle) -> tauri::Result<WebviewWindow> {
    let nav = app.clone();
    let popup = app.clone();
    let builder = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
        .title(TITLE)
        .theme(Some(tauri::Theme::Dark))
        .background_color(Color(16, 21, 19, 255))
        .inner_size(1480., 920.)
        .min_inner_size(1030., 670.)
        .center()
        .prevent_overflow()
        .disable_drag_drop_handler()
        .accept_first_mouse(true)
        .initialization_script(include_str!("desktop.js"))
        .on_navigation(move |url| {
            if url.scheme() == "tauri" && url.host_str() == Some("localhost") {
                return true;
            }
            if local(url) {
                if let Some(cmd) = url.path().strip_prefix("/__desktop/") {
                    let app = nav.clone();
                    let key = cmd.to_string();
                    thread::spawn(move || action(&app, &key));
                    return false;
                }
                if url.path() == "/developers" || url.path() == "/web/studio-guide.html" {
                    open_document(&nav, url.clone());
                    return false;
                }
                return true;
            }
            url.scheme() == "blob" && download_origin(url)
        })
        .on_new_window(move |url, _| {
            if local(&url) {
                open_document(&popup, url);
            } else {
                external(&url);
            }
            NewWindowResponse::Deny
        })
        .on_download(transfer)
        .on_page_load(|w, page| {
            if page.event() != PageLoadEvent::Finished {
                return;
            }
            if page.url().scheme() == "tauri" {
                let _ = w.eval(format!("window.setupActions({})", literal(&origin())));
                connect(w.app_handle());
            } else if local(page.url()) {
                let _ = w.set_title(TITLE);
                w.app_handle()
                    .state::<Runtime>()
                    .note("Workshop webview loaded.");
            }
        });
    #[cfg(feature = "integration-test")]
    let builder = {
        let smoke = if runtime::test_dir().join(".metal-test").is_file() {
            include_str!("metal-smoke.js")
        } else {
            include_str!("smoke.js")
        };
        builder
            .initialization_script(smoke)
            .on_document_title_changed(|w, title| {
                if title.starts_with("QA ") {
                    w.app_handle().state::<Runtime>().note(&title);
                }
            })
    };
    builder.build()
}

fn main() {
    let app = tauri::Builder::default()
        .manage(Runtime::new())
        .manage(State::default())
        .menu(get_menu)
        .on_menu_event(|app, event| action(app, event.id().as_ref()))
        .setup(|app| {
            build_window(app.handle())?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Workshop startup failed");
    app.run(|app, event| match event {
        RunEvent::Reopen { .. } => focus_main(app),
        RunEvent::Exit if !app.state::<State>().approved.load(Ordering::SeqCst) => {
            // macOS may also terminate us through the Dock or a logout request.
            // Never interrupt a running worker in this fallback path.
            if let Err(message) = app.state::<Runtime>().shutdown() {
                app.state::<Runtime>().note(&message);
            }
        }
        RunEvent::WindowEvent {
            label,
            event: WindowEvent::CloseRequested { api, .. },
            ..
        } if label == "main" => {
            if !app.state::<State>().approved.load(Ordering::SeqCst) {
                api.prevent_close();
                request_exit(app);
            }
        }
        RunEvent::ExitRequested { api, .. } => {
            if !app.state::<State>().approved.load(Ordering::SeqCst) {
                api.prevent_exit();
                request_exit(app);
            }
        }
        _ => {}
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn safe_downloads() {
        let dir = std::env::temp_dir();
        let mut used = HashMap::new();
        used.insert("a".into(), vec![dir.join("workshop-test-1234.zip")]);
        assert_eq!(
            available_path(&dir, Path::new("../workshop-test-1234.zip"), &used),
            Some(dir.join("workshop-test-1234 (1).zip"))
        );
        assert!(available_path(&dir, Path::new("hidden.command"), &used).is_none());
    }
}
