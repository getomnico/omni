//! The chats where the user chose "Allow edits for the rest of this chat", per folder. The app
//! keeps this itself, so the workspace can't allow edits for the user. It lasts until the app
//! quits: the chat id comes from the workspace, so a lasting choice would let a workspace reuse
//! an old chat's id to edit without asking.

/// Old choices give way to new ones past this.
const MAX_ALLOWANCES: usize = 500;

#[derive(Debug, Clone, PartialEq, Eq)]
struct Allowance {
    chat_id: String,
    root_id: String,
}

#[derive(Default)]
pub struct EditAllowances {
    /// Oldest first.
    allowed: Vec<Allowance>,
}

impl EditAllowances {
    pub fn allows(&self, chat_id: &str, root_id: &str) -> bool {
        self.allowed
            .iter()
            .any(|a| a.chat_id == chat_id && a.root_id == root_id)
    }

    pub fn allow(&mut self, chat_id: &str, root_id: &str) {
        if self.allows(chat_id, root_id) {
            return;
        }
        self.allowed.push(Allowance {
            chat_id: chat_id.to_owned(),
            root_id: root_id.to_owned(),
        });
        if self.allowed.len() > MAX_ALLOWANCES {
            let excess = self.allowed.len() - MAX_ALLOWANCES;
            self.allowed.drain(..excess);
        }
    }

    /// Forgets every chat's choice for a folder the user stopped sharing.
    pub fn forget_root(&mut self, root_id: &str) {
        self.allowed.retain(|a| a.root_id != root_id);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keeps_each_chat_and_folder_apart() {
        let mut store = EditAllowances::default();
        assert!(!store.allows("chat-1", "root-1"));
        store.allow("chat-1", "root-1");
        assert!(store.allows("chat-1", "root-1"));
        assert!(!store.allows("chat-1", "root-2"));
        assert!(!store.allows("chat-2", "root-1"));
    }

    #[test]
    fn forgets_a_removed_folder() {
        let mut store = EditAllowances::default();
        store.allow("chat-1", "root-1");
        store.allow("chat-1", "root-2");
        store.forget_root("root-1");
        assert!(!store.allows("chat-1", "root-1"));
        assert!(store.allows("chat-1", "root-2"));
    }

    #[test]
    fn drops_the_oldest_past_the_limit() {
        let mut store = EditAllowances::default();
        for n in 0..=MAX_ALLOWANCES {
            store.allow(&format!("chat-{n}"), "root");
        }
        assert!(!store.allows("chat-0", "root"));
        assert!(store.allows(&format!("chat-{MAX_ALLOWANCES}"), "root"));
    }
}
