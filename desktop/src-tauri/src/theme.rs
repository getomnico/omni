//! The light or dark choice made on the workspace page, applied to the whole app: the window frame,
//! the menu bar and the app's own pages, which follow it through prefers-color-scheme.
//! It is saved so the app starts in it, before any workspace page has loaded.

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager, Runtime, Theme};

use crate::local::grants::write_private;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ThemeChoice {
    Light,
    Dark,
    System,
}

impl ThemeChoice {
    pub fn parse(raw: &str) -> Option<ThemeChoice> {
        match raw {
            "light" => Some(ThemeChoice::Light),
            "dark" => Some(ThemeChoice::Dark),
            "system" => Some(ThemeChoice::System),
            _ => None,
        }
    }

    /// None follows the desktop's own setting.
    fn window_theme(self) -> Option<Theme> {
        match self {
            ThemeChoice::Light => Some(Theme::Light),
            ThemeChoice::Dark => Some(Theme::Dark),
            ThemeChoice::System => None,
        }
    }
}

pub struct ThemeStore {
    file: PathBuf,
    current: Mutex<Option<ThemeChoice>>,
}

/// For a window about to be built. GTK applies a new window's theme to the whole app, and a window
/// built without one would put the app back on the desktop's theme.
pub fn window_theme<R: Runtime>(app: &AppHandle<R>) -> Option<Theme> {
    let store = app.try_state::<ThemeStore>()?;
    let current = *store.current.lock().expect("theme lock");
    current.and_then(ThemeChoice::window_theme)
}

impl ThemeStore {
    pub fn new(dir: &Path) -> ThemeStore {
        let file = dir.join("theme.json");
        let current = Mutex::new(load(&file));
        ThemeStore { file, current }
    }

    fn save(&self, choice: ThemeChoice) {
        let saved = serde_json::to_vec(&choice)
            .map_err(std::io::Error::other)
            .and_then(|bytes| write_private(&self.file, &bytes));
        if let Err(err) = saved {
            tracing::warn!("The theme couldn't be saved: {err}");
        }
    }

    pub fn apply(&self, app: &AppHandle, choice: ThemeChoice) {
        let changed = self.current.lock().expect("theme lock").replace(choice) != Some(choice);
        if changed {
            self.save(choice);
            app.set_theme(choice.window_theme());
        }
    }
}

fn load(file: &Path) -> Option<ThemeChoice> {
    serde_json::from_slice(&fs::read(file).ok()?).ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keeps_the_choice_between_launches() {
        let dir = std::env::temp_dir().join(format!("omni-theme-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("theme.json");
        assert_eq!(load(&file), None);
        ThemeStore::new(&dir).save(ThemeChoice::Dark);
        assert_eq!(load(&file), Some(ThemeChoice::Dark));
    }

    #[test]
    fn system_follows_the_desktop() {
        assert_eq!(ThemeChoice::parse("system").unwrap().window_theme(), None);
        assert_eq!(
            ThemeChoice::parse("dark").unwrap().window_theme(),
            Some(Theme::Dark)
        );
        assert_eq!(ThemeChoice::parse("bright"), None);
    }
}
