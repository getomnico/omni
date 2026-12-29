//! What the app shows when the workspace asks to change a file: the same diff the chat shows.

use serde::Serialize;

use super::protocol::ToolCall;

/// Lines past this are left out of the question, so a huge write can't stall the window.
const MAX_PREVIEW_LINES: usize = 400;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum DiffKind {
    Removed,
    Added,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct DiffLine {
    pub kind: DiffKind,
    pub text: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EditQuestion {
    pub path: String,
    pub folder_label: String,
    /// A write creates the file or replaces all of it, so there's nothing to compare against.
    pub is_write: bool,
    /// A write over a file that's already there.
    pub replaces: bool,
    pub lines: Vec<DiffLine>,
    /// How many lines were left out of `lines`.
    pub hidden_lines: usize,
}

fn diff_lines(text: &str, kind: DiffKind) -> impl Iterator<Item = DiffLine> + '_ {
    (!text.is_empty())
        .then(|| text.split('\n'))
        .into_iter()
        .flatten()
        .map(move |line| DiffLine {
            kind,
            text: line.to_owned(),
        })
}

impl EditQuestion {
    /// The question for a change to a file, or None for a call that doesn't change one.
    pub fn for_call(call: &ToolCall, folder_label: &str, replaces: bool) -> Option<EditQuestion> {
        let (path, is_write, all): (&str, bool, Vec<DiffLine>) = match call {
            ToolCall::EditFile {
                path,
                old_text,
                new_text,
            } => (
                path,
                false,
                diff_lines(old_text, DiffKind::Removed)
                    .chain(diff_lines(new_text, DiffKind::Added))
                    .collect(),
            ),
            ToolCall::WriteFile { path, content } => {
                (path, true, diff_lines(content, DiffKind::Added).collect())
            }
            _ => return None,
        };
        let hidden_lines = all.len().saturating_sub(MAX_PREVIEW_LINES);
        let mut lines = all;
        lines.truncate(MAX_PREVIEW_LINES);
        Some(EditQuestion {
            path: path.to_owned(),
            folder_label: folder_label.to_owned(),
            is_write,
            replaces: is_write && replaces,
            lines,
            hidden_lines,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn line(kind: DiffKind, text: &str) -> DiffLine {
        DiffLine {
            kind,
            text: text.into(),
        }
    }

    #[test]
    fn an_edit_shows_what_goes_and_what_comes() {
        let call = ToolCall::EditFile {
            path: "todo.txt".into(),
            old_text: "bread".into(),
            new_text: "bread\nmilk".into(),
        };
        let question = EditQuestion::for_call(&call, "notes", false).unwrap();
        assert_eq!(question.path, "todo.txt");
        assert_eq!(question.folder_label, "notes");
        assert!(!question.is_write);
        assert_eq!(
            question.lines,
            [
                line(DiffKind::Removed, "bread"),
                line(DiffKind::Added, "bread"),
                line(DiffKind::Added, "milk"),
            ]
        );
        assert_eq!(question.hidden_lines, 0);
    }

    #[test]
    fn a_long_write_is_cut_short() {
        let content = (0..MAX_PREVIEW_LINES + 5)
            .map(|n| n.to_string())
            .collect::<Vec<_>>()
            .join("\n");
        let call = ToolCall::WriteFile {
            path: "big.txt".into(),
            content,
        };
        let question = EditQuestion::for_call(&call, "notes", false).unwrap();
        assert!(question.is_write);
        assert_eq!(question.lines.len(), MAX_PREVIEW_LINES);
        assert_eq!(question.hidden_lines, 5);
    }

    #[test]
    fn an_empty_side_has_no_lines() {
        let call = ToolCall::EditFile {
            path: "a.txt".into(),
            old_text: "x".into(),
            new_text: String::new(),
        };
        let question = EditQuestion::for_call(&call, "notes", false).unwrap();
        assert_eq!(question.lines, [line(DiffKind::Removed, "x")]);
    }

    #[test]
    fn reads_are_not_questions() {
        let call = ToolCall::ListDir { path: ".".into() };
        assert_eq!(EditQuestion::for_call(&call, "notes", false), None);
    }
}
