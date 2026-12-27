use serde::Deserialize;
use serde_json::{Map, Value as JsonValue, json};
use shared::models::ActionResponse;

/// The `result` of a `tools/call` request.
#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct McpToolResult {
    content: Vec<McpContent>,
    structured_content: Option<Map<String, JsonValue>>,
    #[serde(default)]
    is_error: bool,
}

#[derive(Debug, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
enum McpContent {
    Text {
        text: String,
    },
    Image {
        #[serde(rename = "mimeType")]
        mime_type: String,
    },
    Audio {
        #[serde(rename = "mimeType")]
        mime_type: String,
    },
    Resource {
        resource: McpEmbeddedResource,
    },
    ResourceLink {
        uri: String,
    },
    #[serde(other)]
    Unknown,
}

#[derive(Debug, Deserialize)]
struct McpEmbeddedResource {
    uri: String,
    text: Option<String>,
}

impl McpContent {
    fn into_text(self) -> String {
        match self {
            Self::Text { text } => text,
            Self::Image { mime_type } | Self::Audio { mime_type } => {
                format!("[binary: {mime_type}]")
            }
            Self::Resource { resource } => resource.text.unwrap_or(resource.uri),
            Self::ResourceLink { uri } => uri,
            Self::Unknown => "[unsupported content]".to_string(),
        }
    }
}

impl McpToolResult {
    /// Callers of `/action` expect the envelope that connector SDKs return.
    pub fn into_action_response(self) -> ActionResponse {
        let text = self
            .content
            .into_iter()
            .map(McpContent::into_text)
            .collect::<Vec<_>>()
            .join("\n");
        if self.is_error {
            return ActionResponse::failure(if text.is_empty() {
                "MCP tool failed without an error message".to_string()
            } else {
                text
            });
        }
        match self.structured_content {
            Some(structured) => ActionResponse::success(JsonValue::Object(structured)),
            None => ActionResponse::success(json!({ "content": text })),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn convert(result: JsonValue) -> ActionResponse {
        serde_json::from_value::<McpToolResult>(result)
            .unwrap()
            .into_action_response()
    }

    #[test]
    fn text_content_becomes_the_result() {
        let response = convert(json!({
            "content": [
                { "type": "text", "text": "first" },
                { "type": "image", "data": "aGk=", "mimeType": "image/png" },
                { "type": "resource", "resource": { "uri": "file:///a", "text": "second" } },
            ]
        }));
        assert_eq!(response.status, "success");
        assert_eq!(
            response.result,
            Some(json!({ "content": "first\n[binary: image/png]\nsecond" }))
        );
    }

    #[test]
    fn structured_content_is_preferred() {
        let response = convert(json!({
            "content": [{ "type": "text", "text": "{\"count\":2}" }],
            "structuredContent": { "count": 2 },
        }));
        assert_eq!(response.result, Some(json!({ "count": 2 })));
    }

    #[test]
    fn tool_errors_become_failures() {
        let response = convert(json!({
            "content": [{ "type": "text", "text": "Repository not found" }],
            "isError": true,
        }));
        assert_eq!(response.status, "error");
        assert_eq!(response.error.as_deref(), Some("Repository not found"));
    }

    #[test]
    fn a_result_without_content_is_rejected() {
        assert!(serde_json::from_value::<McpToolResult>(json!({})).is_err());
    }
}
