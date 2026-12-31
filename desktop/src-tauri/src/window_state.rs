//! The main window's size and position, kept between launches. The window is recreated when the
//! user signs in or out, so this is keyed on nothing but the app.

use std::fs;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use tauri::{LogicalPosition, LogicalSize, Monitor, Runtime, WebviewWindow};

use crate::local::grants::write_private;

pub const DEFAULT_WIDTH: f64 = 1280.0;
pub const DEFAULT_HEIGHT: f64 = 860.0;

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Bounds {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct WindowState {
    pub bounds: Bounds,
    pub maximized: bool,
}

pub struct WindowStateStore {
    file: PathBuf,
}

/// Whether any monitor shows enough of the bounds; a saved position on an unplugged monitor is dropped.
fn visible(bounds: &Bounds, monitors: &[Monitor]) -> bool {
    monitors.iter().any(|monitor| {
        let scale = monitor.scale_factor();
        let area = monitor.work_area();
        let (ax, ay) = (
            area.position.x as f64 / scale,
            area.position.y as f64 / scale,
        );
        let (aw, ah) = (
            area.size.width as f64 / scale,
            area.size.height as f64 / scale,
        );
        let overlap_x = (bounds.x + bounds.width).min(ax + aw) - bounds.x.max(ax);
        let overlap_y = (bounds.y + bounds.height).min(ay + ah) - bounds.y.max(ay);
        overlap_x >= 100.0 && overlap_y >= 50.0
    })
}

impl WindowStateStore {
    pub fn new(dir: &Path) -> WindowStateStore {
        WindowStateStore {
            file: dir.join("window-state.json"),
        }
    }

    pub fn load(&self) -> Option<WindowState> {
        serde_json::from_slice(&fs::read(&self.file).ok()?).ok()
    }

    /// Applies the saved state, or leaves the window at its default size, centred.
    pub fn restore<R: Runtime>(&self, window: &WebviewWindow<R>) {
        let monitors = window.available_monitors().unwrap_or_default();
        let Some(state) = self.load().filter(|s| visible(&s.bounds, &monitors)) else {
            let _ = window.center();
            return;
        };
        let _ = window.set_size(LogicalSize::new(state.bounds.width, state.bounds.height));
        let _ = window.set_position(LogicalPosition::new(state.bounds.x, state.bounds.y));
        if state.maximized {
            let _ = window.maximize();
        }
    }

    pub fn save<R: Runtime>(&self, window: &WebviewWindow<R>) {
        let maximized = window.is_maximized().unwrap_or(false);
        let previous = self.load();
        // A maximized window keeps the bounds it had before, so un-maximizing after a restart works.
        let bounds = match (maximized, previous) {
            (true, Some(previous)) => previous.bounds,
            _ => {
                let (Ok(scale), Ok(position), Ok(size)) = (
                    window.scale_factor(),
                    window.outer_position(),
                    window.inner_size(),
                ) else {
                    return;
                };
                let position = position.to_logical::<f64>(scale);
                let size = size.to_logical::<f64>(scale);
                Bounds {
                    x: position.x,
                    y: position.y,
                    width: size.width,
                    height: size.height,
                }
            }
        };
        let state = WindowState { bounds, maximized };
        if Some(state) == previous {
            return;
        }
        if let Ok(content) = serde_json::to_vec(&state) {
            let _ = write_private(&self.file, &content);
        }
    }
}
