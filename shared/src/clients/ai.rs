use anyhow::{Result, anyhow};
use futures_util::{Stream, StreamExt};
use reqwest::header::RETRY_AFTER;
use reqwest::{Client, Response, StatusCode, multipart};
use serde::{Deserialize, Serialize};
use std::pin::Pin;
use tracing::error;

use crate::callers::CALLER_SECRET_HEADER;
use crate::telemetry::http_client::RequestBuilderExt;

#[derive(Serialize)]
pub struct EmbeddingRequest {
    pub texts: Vec<String>,
    pub task: Option<String>,
    pub chunk_size: Option<i32>,
    pub chunking_mode: Option<String>,
    pub priority: Option<String>, // "high", "normal", or "low"
}

#[derive(Deserialize)]
pub struct EmbeddingResponse {
    pub embeddings: Vec<Vec<Vec<f32>>>, // embeddings per text per chunk
    pub chunks_count: Vec<i32>,         // number of chunks per text
    pub chunks: Vec<Vec<(i32, i32)>>,   // character offset spans for each chunk
    pub model_name: String,             // name of the model used for embeddings
}

#[derive(Debug, Clone)]
pub struct TextEmbedding {
    pub chunk_embeddings: Vec<Vec<f32>>,
    pub chunk_spans: Vec<(i32, i32)>, // character start/end offsets
    pub model_name: String,           // name of the model used for embeddings
}

/// What a `/prompt` call is for, so the AI service can record its token usage.
#[derive(Debug, Clone, Copy, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum PromptPurpose {
    SearchSummary,
    SuggestedQuestions,
}

#[derive(Serialize)]
pub struct PromptRequest {
    pub prompt: String,
    pub max_tokens: Option<i32>,
    pub temperature: Option<f32>,
    pub top_p: Option<f32>,
    pub stream: Option<bool>,
    pub purpose: PromptPurpose,
    pub user_id: Option<String>,
}

/// Longer than the AI service's own limit per file (OCR_TIMEOUT_SECONDS plus
/// 5 minutes, 15 minutes by default) plus time in its queue.
const EXTRACT_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(30 * 60);

#[derive(Deserialize)]
struct ExtractTextResponse {
    text: String,
}

#[derive(Deserialize)]
struct ErrorResponse {
    detail: String,
}

#[derive(Debug, thiserror::Error)]
pub enum ExtractTextError {
    /// The AI service, or the Docling service behind it, is busy or down, or
    /// its worker crashed or ran out of time; the file can be sent again later.
    #[error("{reason}")]
    Unavailable {
        reason: String,
        retry_after_secs: Option<u64>,
    },
    /// The file could not be read; sending it again won't help.
    #[error("{0}")]
    Unreadable(String),
    /// The AI service failed on the request.
    #[error("{0}")]
    Failed(String),
}

#[derive(Clone)]
pub struct AIClient {
    client: Client,
    base_url: String,
    caller_secret: String,
}

impl AIClient {
    /// `caller_secret` is the secret of the service that makes the calls.
    pub fn new(ai_service_url: String, caller_secret: String) -> Self {
        Self {
            client: Client::new(),
            base_url: ai_service_url,
            caller_secret,
        }
    }

    pub async fn generate_embeddings(&self, texts: Vec<String>) -> Result<Vec<TextEmbedding>> {
        self.generate_embeddings_with_options(
            texts,
            Some("query".to_string()),
            None,
            Some("none".to_string()),
            None, // Default priority
        )
        .await
    }

    pub async fn generate_embeddings_with_options(
        &self,
        texts: Vec<String>,
        task: Option<String>,
        chunk_size: Option<i32>,
        chunking_mode: Option<String>,
        priority: Option<String>,
    ) -> Result<Vec<TextEmbedding>> {
        let request = EmbeddingRequest {
            texts,
            task,
            chunk_size,
            chunking_mode,
            priority,
        };

        let response = self
            .client
            .post(format!("{}/embeddings", self.base_url))
            .header(CALLER_SECRET_HEADER, &self.caller_secret)
            .json(&request)
            .with_trace_context()
            .send()
            .await;

        match response {
            Ok(res) => {
                if res.status().is_success() {
                    let embedding_response: EmbeddingResponse = res.json().await?;

                    let mut result = Vec::new();
                    for (i, text_embeddings) in embedding_response.embeddings.iter().enumerate() {
                        let chunk_spans = embedding_response
                            .chunks
                            .get(i)
                            .cloned()
                            .unwrap_or_default();
                        result.push(TextEmbedding {
                            chunk_embeddings: text_embeddings.clone(),
                            chunk_spans,
                            model_name: embedding_response.model_name.clone(),
                        });
                    }

                    Ok(result)
                } else {
                    error!(
                        "AI service returned error status: {}, embeddings gen failed.",
                        res.status()
                    );
                    let status_code = res.status();
                    let resp_text = res.text().await?;
                    Err(anyhow!(
                        "Embeddings API failed with error: [{}] {:?}",
                        status_code,
                        resp_text
                    ))
                }
            }
            Err(e) => {
                error!("Failed to connect to embeddings API: {:?}", e);
                Err(anyhow!("Failed to connect to embeddings API: {:?}.", e))
            }
        }
    }

    // Keep backward compatibility method for single text
    #[deprecated(note = "Use generate_embeddings instead")]
    pub async fn generate_embedding(&self, text: &str) -> Result<Vec<f32>> {
        let embeddings = self.generate_embeddings(vec![text.to_string()]).await?;
        if let Some(first_text) = embeddings.first() {
            if let Some(first_chunk) = first_text.chunk_embeddings.first() {
                return Ok(first_chunk.clone());
            }
        }
        Ok(vec![0.0; 1024])
    }

    /// Stream AI response from the prompt endpoint
    pub async fn stream_prompt(
        &self,
        prompt: &str,
        purpose: PromptPurpose,
        user_id: Option<&str>,
    ) -> Result<Pin<Box<dyn Stream<Item = Result<String>> + Send>>> {
        let request = PromptRequest {
            prompt: prompt.to_string(),
            max_tokens: Some(512),
            temperature: Some(0.7),
            top_p: Some(0.9),
            stream: Some(true),
            purpose,
            user_id: user_id.map(str::to_string),
        };

        let response = self
            .client
            .post(format!("{}/prompt", self.base_url))
            .header(CALLER_SECRET_HEADER, &self.caller_secret)
            .json(&request)
            .with_trace_context()
            .send()
            .await?;

        if !response.status().is_success() {
            return Err(anyhow::anyhow!(
                "AI service returned error status: {}",
                response.status()
            ));
        }

        // Get the actual streaming bytes from the response
        let byte_stream = response.bytes_stream();

        // Convert bytes stream to string stream with proper UTF-8 handling
        let string_stream = {
            let mut buffer = Vec::new();
            byte_stream.map(move |chunk_result| {
                match chunk_result {
                    Ok(chunk) => {
                        // Add new bytes to buffer
                        buffer.extend_from_slice(&chunk);

                        // Try to convert buffer to UTF-8 string
                        match std::str::from_utf8(&buffer) {
                            Ok(valid_str) => {
                                // All bytes form valid UTF-8, return the string and clear buffer
                                let result = valid_str.to_string();
                                buffer.clear();
                                Ok(result)
                            }
                            Err(error) => {
                                // Check if error is due to incomplete UTF-8 sequence at the end
                                let valid_up_to = error.valid_up_to();
                                if valid_up_to > 0 {
                                    // Extract valid UTF-8 portion
                                    let valid_str = std::str::from_utf8(&buffer[..valid_up_to])
                                        .expect("Should be valid UTF-8");
                                    let result = valid_str.to_string();

                                    // Keep incomplete bytes in buffer for next chunk
                                    buffer.drain(..valid_up_to);
                                    Ok(result)
                                } else {
                                    // No valid UTF-8 at all, keep accumulating
                                    Ok(String::new())
                                }
                            }
                        }
                    }
                    Err(e) => Err(anyhow!("Stream error: {}", e)),
                }
            })
        };

        Ok(Box::pin(string_stream))
    }

    /// Text of a file for the index, read by the AI service: by Docling when
    /// an admin enabled it for the format, else by its built-in readers. The
    /// AI service cuts the text to `max_text_bytes`.
    pub async fn extract_text(
        &self,
        data: Vec<u8>,
        mime_type: &str,
        filename: Option<&str>,
        max_spreadsheet_rows: usize,
        max_text_bytes: usize,
    ) -> Result<String, ExtractTextError> {
        let mut form = multipart::Form::new()
            .part("file", multipart::Part::bytes(data).file_name("upload"))
            .text("mime_type", mime_type.to_string())
            .text("max_spreadsheet_rows", max_spreadsheet_rows.to_string())
            .text("max_text_bytes", max_text_bytes.to_string());
        if let Some(filename) = filename {
            form = form.text("filename", filename.to_string());
        }
        let response = self
            .client
            .post(format!("{}/extract", self.base_url))
            .header(CALLER_SECRET_HEADER, &self.caller_secret)
            .multipart(form)
            .timeout(EXTRACT_TIMEOUT)
            .with_trace_context()
            .send()
            .await
            .map_err(|e| ExtractTextError::Unavailable {
                reason: format!("Failed to reach the AI service: {}", e),
                retry_after_secs: None,
            })?;

        let status = response.status();
        if status.is_success() {
            return response
                .json::<ExtractTextResponse>()
                .await
                .map(|body| body.text)
                .map_err(|e| {
                    ExtractTextError::Failed(format!("Unexpected extraction response: {}", e))
                });
        }
        let retry_after_secs = response
            .headers()
            .get(RETRY_AFTER)
            .and_then(|value| value.to_str().ok())
            .and_then(|value| value.trim().parse::<u64>().ok());
        let (detail, from_extraction) = error_detail(response).await;
        match status {
            StatusCode::TOO_MANY_REQUESTS
            | StatusCode::BAD_GATEWAY
            | StatusCode::SERVICE_UNAVAILABLE
            | StatusCode::GATEWAY_TIMEOUT => Err(ExtractTextError::Unavailable {
                reason: detail,
                retry_after_secs,
            }),
            // FastAPI answers 422 for a malformed request too, with a list of
            // errors as its detail.
            StatusCode::UNPROCESSABLE_ENTITY if from_extraction => {
                Err(ExtractTextError::Unreadable(detail))
            }
            _ => Err(ExtractTextError::Failed(format!(
                "AI service answered {}: {}",
                status, detail
            ))),
        }
    }
}

/// The `detail` of a FastAPI error response and true, or the body as it is
/// and false when it has no text detail (validation errors carry a list).
async fn error_detail(response: Response) -> (String, bool) {
    match response.text().await {
        Ok(body) => match serde_json::from_str::<ErrorResponse>(&body) {
            Ok(error) => (error.detail, true),
            Err(_) => (body, false),
        },
        Err(e) => (format!("Failed to read the response: {}", e), false),
    }
}
