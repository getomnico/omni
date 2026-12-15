//! The device channel's wire format, shared with the workspace's `/api/desktop/channel` endpoints.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

use super::command_runner::{DEFAULT_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS};

pub const DEFAULT_READ_LIMIT: u64 = 2000;
pub const MAX_COMMAND_CHARS: usize = 8000;
pub const RESULT_CAP_BYTES: usize = 256 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ToolName {
    LocalListDir,
    LocalGlob,
    LocalGrep,
    LocalReadFile,
    LocalEditFile,
    LocalWriteFile,
    LocalRunCommand,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ToolCall {
    ListDir {
        path: String,
    },
    Glob {
        pattern: String,
        path: String,
    },
    Grep {
        pattern: String,
        path: String,
        glob: Option<String>,
        case_insensitive: bool,
    },
    ReadFile {
        path: String,
        offset: u64,
        limit: u64,
    },
    EditFile {
        path: String,
        old_text: String,
        new_text: String,
    },
    WriteFile {
        path: String,
        content: String,
    },
    RunCommand {
        command: String,
        timeout_seconds: u64,
    },
}

impl ToolCall {
    pub fn name(&self) -> ToolName {
        match self {
            ToolCall::ListDir { .. } => ToolName::LocalListDir,
            ToolCall::Glob { .. } => ToolName::LocalGlob,
            ToolCall::Grep { .. } => ToolName::LocalGrep,
            ToolCall::ReadFile { .. } => ToolName::LocalReadFile,
            ToolCall::EditFile { .. } => ToolName::LocalEditFile,
            ToolCall::WriteFile { .. } => ToolName::LocalWriteFile,
            ToolCall::RunCommand { .. } => ToolName::LocalRunCommand,
        }
    }

    pub fn is_write(&self) -> bool {
        matches!(self, ToolCall::EditFile { .. } | ToolCall::WriteFile { .. })
    }

    /// The path, or for a command the command line, for the activity log.
    pub fn subject(&self) -> &str {
        match self {
            ToolCall::ListDir { path }
            | ToolCall::Glob { path, .. }
            | ToolCall::Grep { path, .. }
            | ToolCall::ReadFile { path, .. }
            | ToolCall::EditFile { path, .. }
            | ToolCall::WriteFile { path, .. } => path,
            ToolCall::RunCommand { command, .. } => command,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ToolRequest {
    pub id: String,
    pub chat_id: String,
    pub root_id: String,
    pub approval_id: Option<String>,
    pub call: ToolCall,
}

/// How the app decided about a command. The app asks the user itself, so the workspace only
/// records the answer; it can't approve a command for the app.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct CommandDecision {
    pub decision: DecisionKind,
    /// The stored prefix that let the command run without asking.
    pub prefix: Option<String>,
    pub decided_at: String,
    /// None when the command didn't run, or was stopped or timed out.
    pub exit_code: Option<i32>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum DecisionKind {
    Approved,
    Declined,
    AllowedByPrefix,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ToolResult {
    pub id: String,
    pub ok: bool,
    pub content: Option<String>,
    pub error: Option<String>,
    /// Set for commands the app decided about; None for file tools and refused commands.
    pub command: Option<CommandDecision>,
}

impl ToolResult {
    pub fn success(id: &str, content: String, command: Option<CommandDecision>) -> ToolResult {
        ToolResult {
            id: id.to_owned(),
            ok: true,
            content: Some(content),
            error: None,
            command,
        }
    }

    pub fn failure(
        id: &str,
        error: impl Into<String>,
        command: Option<CommandDecision>,
    ) -> ToolResult {
        ToolResult {
            id: id.to_owned(),
            ok: false,
            content: None,
            error: Some(error.into()),
            command,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct RootAnnouncement {
    pub root_id: String,
    pub label: String,
    pub read_only: bool,
    pub allow_commands: bool,
}

/// A request the app can't make sense of. Its id, when there is one, still gets an error result.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("{message}")]
pub struct BadRequest {
    pub message: String,
    pub id: Option<String>,
}

fn bad(message: impl Into<String>, id: Option<&str>) -> BadRequest {
    BadRequest {
        message: message.into(),
        id: id.map(str::to_owned),
    }
}

fn as_object<'a>(
    raw: &'a Value,
    what: &str,
    id: Option<&str>,
) -> Result<&'a Map<String, Value>, BadRequest> {
    raw.as_object()
        .ok_or_else(|| bad(format!("{what} must be an object"), id))
}

struct Reader<'a> {
    fields: &'a Map<String, Value>,
    id: Option<&'a str>,
}

impl Reader<'_> {
    fn get(&self, name: &str) -> Option<&Value> {
        self.fields.get(name).filter(|value| !value.is_null())
    }

    fn string(&self, name: &str) -> Result<String, BadRequest> {
        match self.fields.get(name) {
            Some(Value::String(value)) => Ok(value.clone()),
            _ => Err(bad(format!("{name} must be a string"), self.id)),
        }
    }

    fn optional_string(&self, name: &str) -> Result<Option<String>, BadRequest> {
        match self.get(name) {
            None => Ok(None),
            Some(Value::String(value)) => Ok(Some(value.clone())),
            Some(_) => Err(bad(format!("{name} must be a string"), self.id)),
        }
    }

    fn path(&self) -> Result<String, BadRequest> {
        Ok(self.optional_string("path")?.unwrap_or_else(|| ".".into()))
    }

    fn boolean(&self, name: &str, fallback: bool) -> Result<bool, BadRequest> {
        match self.get(name) {
            None => Ok(fallback),
            Some(Value::Bool(value)) => Ok(*value),
            Some(_) => Err(bad(format!("{name} must be true or false"), self.id)),
        }
    }

    fn int_in_range(
        &self,
        name: &str,
        fallback: u64,
        min: u64,
        max: u64,
    ) -> Result<u64, BadRequest> {
        match self.get(name) {
            None => Ok(fallback),
            Some(value) => match value.as_u64() {
                Some(n) if (min..=max).contains(&n) => Ok(n),
                _ => Err(bad(
                    format!("{name} must be a whole number from {min} to {max}"),
                    self.id,
                )),
            },
        }
    }

    fn positive_int(&self, name: &str, fallback: u64) -> Result<u64, BadRequest> {
        match self.get(name) {
            None => Ok(fallback),
            Some(value) => match value.as_u64() {
                Some(n) if n >= 1 => Ok(n),
                _ => Err(bad(
                    format!("{name} must be a whole number of at least 1"),
                    self.id,
                )),
            },
        }
    }
}

fn parse_call(tool: &str, input: &Map<String, Value>, id: &str) -> Result<ToolCall, BadRequest> {
    let r = Reader {
        fields: input,
        id: Some(id),
    };
    Ok(match tool {
        "local_list_dir" => ToolCall::ListDir { path: r.path()? },
        "local_glob" => ToolCall::Glob {
            pattern: r.string("pattern")?,
            path: r.path()?,
        },
        "local_grep" => ToolCall::Grep {
            pattern: r.string("pattern")?,
            path: r.path()?,
            glob: r.optional_string("glob")?,
            case_insensitive: r.boolean("case_insensitive", false)?,
        },
        "local_read_file" => ToolCall::ReadFile {
            path: r.string("path")?,
            offset: r.positive_int("offset", 1)?,
            limit: r.positive_int("limit", DEFAULT_READ_LIMIT)?,
        },
        "local_edit_file" => ToolCall::EditFile {
            path: r.string("path")?,
            old_text: r.string("old_text")?,
            new_text: r.string("new_text")?,
        },
        "local_write_file" => ToolCall::WriteFile {
            path: r.string("path")?,
            content: r.string("content")?,
        },
        "local_run_command" => {
            let command = r.string("command")?;
            if command.trim().is_empty() {
                return Err(bad("command is empty", Some(id)));
            }
            if command.chars().count() > MAX_COMMAND_CHARS {
                return Err(bad(
                    format!("command is over {MAX_COMMAND_CHARS} characters"),
                    Some(id),
                ));
            }
            ToolCall::RunCommand {
                command,
                timeout_seconds: r.int_in_range(
                    "timeout_seconds",
                    DEFAULT_TIMEOUT_SECONDS,
                    1,
                    MAX_TIMEOUT_SECONDS,
                )?,
            }
        }
        other => return Err(bad(format!("Unknown tool: {other}"), Some(id))),
    })
}

/// Parses the data of a `tool_request` event.
pub fn parse_tool_request(raw: &Value) -> Result<ToolRequest, BadRequest> {
    let fields = as_object(raw, "Request", None)?;
    let id = match fields.get("id") {
        Some(Value::String(id)) if !id.is_empty() => id.as_str(),
        _ => return Err(bad("Request has no id", None)),
    };
    let r = Reader {
        fields,
        id: Some(id),
    };
    let chat_id = r.string("chat_id")?;
    let root_id = r.string("root_id")?;
    let tool = r.string("tool")?;
    let approval_id = r.optional_string("approval_id")?.filter(|a| !a.is_empty());
    let input = as_object(
        fields.get("input").unwrap_or(&Value::Null),
        "input",
        Some(id),
    )?;
    let call = parse_call(&tool, input, id)?;
    Ok(ToolRequest {
        id: id.to_owned(),
        chat_id,
        root_id,
        approval_id,
        call,
    })
}

/// Parses the data of a `tool_cancel` event: the workspace stopped waiting for a request.
pub fn parse_tool_cancel(raw: &Value) -> Result<String, BadRequest> {
    let fields = as_object(raw, "Cancel", None)?;
    match fields.get("id") {
        Some(Value::String(id)) if !id.is_empty() => Ok(id.clone()),
        _ => Err(bad("Cancel has no id", None)),
    }
}

/// Parses the data of a `pick_folder` event: the user asked, in the workspace, to share a folder.
pub fn parse_pick_folder(raw: &Value) -> Result<String, BadRequest> {
    let fields = as_object(raw, "Folder request", None)?;
    match fields.get("id") {
        Some(Value::String(id)) if !id.is_empty() => Ok(id.clone()),
        _ => Err(bad("Folder request has no id", None)),
    }
}

/// Cuts content to the channel's cap on a UTF-8 character boundary, with a note saying so.
pub fn cap_content(content: String) -> String {
    let total = content.len();
    if total <= RESULT_CAP_BYTES {
        return content;
    }
    let note = format!(
        "\n\n[Result cut at 256 KB of {total} bytes. Ask for less, for example with offset and limit.]"
    );
    let mut end = RESULT_CAP_BYTES - note.len();
    while !content.is_char_boundary(end) {
        end -= 1;
    }
    let mut out = content;
    out.truncate(end);
    out.push_str(&note);
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn parses_requests_with_defaults() {
        let request = parse_tool_request(&json!({
            "id": "r1", "chat_id": "c", "root_id": "root", "tool": "local_read_file",
            "approval_id": "", "input": { "path": "a.txt" }
        }))
        .unwrap();
        assert_eq!(request.approval_id, None);
        assert_eq!(
            request.call,
            ToolCall::ReadFile {
                path: "a.txt".into(),
                offset: 1,
                limit: DEFAULT_READ_LIMIT
            }
        );
        let grep = parse_tool_request(&json!({
            "id": "r2", "chat_id": "c", "root_id": "root", "tool": "local_grep", "approval_id": null,
            "input": { "pattern": "x" }
        }))
        .unwrap();
        assert_eq!(
            grep.call,
            ToolCall::Grep {
                pattern: "x".into(),
                path: ".".into(),
                glob: None,
                case_insensitive: false
            }
        );
    }

    #[test]
    fn bad_requests_keep_their_id() {
        let err = parse_tool_request(&json!({
            "id": "r1", "chat_id": "c", "root_id": "root", "tool": "local_read_file", "input": { "path": 3 }
        }))
        .unwrap_err();
        assert_eq!(err.id.as_deref(), Some("r1"));
        let err = parse_tool_request(&json!({
            "id": "r2", "chat_id": "c", "root_id": "root", "tool": "rm_rf", "input": {}
        }))
        .unwrap_err();
        assert_eq!(err.message, "Unknown tool: rm_rf");
        assert_eq!(
            parse_tool_request(&json!({ "tool": "x" })).unwrap_err().id,
            None
        );
        let err = parse_tool_request(&json!({
            "id": "r3", "chat_id": "c", "root_id": "root", "tool": "local_read_file",
            "input": { "path": "a", "offset": 0 }
        }))
        .unwrap_err();
        assert!(err.message.contains("at least 1"));
    }

    #[test]
    fn checks_commands() {
        let parse = |input: Value| {
            parse_tool_request(
                &json!({ "id": "r", "chat_id": "c", "root_id": "x", "tool": "local_run_command", "input": input }),
            )
        };
        assert_eq!(
            parse(json!({ "command": "npm test" })).unwrap().call,
            ToolCall::RunCommand {
                command: "npm test".into(),
                timeout_seconds: DEFAULT_TIMEOUT_SECONDS
            }
        );
        assert!(parse(json!({ "command": "  " })).is_err());
        assert!(parse(json!({ "command": "ls", "timeout_seconds": 601 })).is_err());
        assert!(parse(json!({ "command": "x".repeat(MAX_COMMAND_CHARS + 1) })).is_err());
    }

    #[test]
    fn caps_content_on_a_character_boundary() {
        let content = "é".repeat(RESULT_CAP_BYTES);
        let capped = cap_content(content);
        assert!(capped.len() <= RESULT_CAP_BYTES);
        assert!(capped.ends_with("offset and limit.]"));
        assert_eq!(cap_content("short".into()), "short");
    }

    #[test]
    fn serializes_results_with_nulls() {
        let value = serde_json::to_value(ToolResult::failure("r", "nope", None)).unwrap();
        assert_eq!(
            value,
            json!({ "id": "r", "ok": false, "content": null, "error": "nope", "command": null })
        );
    }
}
