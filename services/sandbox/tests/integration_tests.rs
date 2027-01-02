mod common;

use base64::Engine;
use base64::engine::general_purpose::STANDARD as BASE64;
use std::time::Duration;

use serde_json::{Value, json};

use common::SandboxTestFixture;

// ---------------------------------------------------------------------------
// Component build validation
// ---------------------------------------------------------------------------

#[tokio::test]
async fn test_component_build_rejects_invalid_paths_before_compilation() {
    let f = SandboxTestFixture::shared().await;

    let response = f
        .client
        .post(f.url("/components/build"))
        .json(&json!({
            "source_path": "../App.svelte",
            "output_path": "result.html",
            "chat_id": "component-validation"
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(response.status(), 400);
    let body: Value = response.json().await.unwrap();
    assert!(body["detail"].as_str().unwrap().contains("Path"));
}

// ---------------------------------------------------------------------------
// Execution tests
// ---------------------------------------------------------------------------

#[tokio::test]
async fn test_bash_execution() {
    let f = SandboxTestFixture::shared().await;

    let resp = f
        .client
        .post(f.url("/execute/bash"))
        .json(&json!({ "command": "echo hello", "chat_id": "bash-test" }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["exit_code"], 0);
    assert_eq!(body["stdout"].as_str().unwrap().trim(), "hello");

    // pwd should be the chat dir under /scratch/
    let resp = f
        .client
        .post(f.url("/execute/bash"))
        .json(&json!({ "command": "pwd", "chat_id": "bash-test" }))
        .send()
        .await
        .unwrap();
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["exit_code"], 0);
    let cwd = body["stdout"].as_str().unwrap().trim();
    assert_eq!(cwd, "/scratch/bash-test");
}

#[tokio::test]
async fn test_python_execution_and_cleanup() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "python-test";

    let resp = f
        .client
        .post(f.url("/execute/python"))
        .json(&json!({ "code": "print('hello')", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["exit_code"], 0);
    assert_eq!(body["stdout"].as_str().unwrap().trim(), "hello");

    // _script.py should have been cleaned up
    let resp = f
        .client
        .post(f.url("/files/stat"))
        .json(&json!({ "path": "_script.py", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["exists"], false);
}

#[tokio::test]
async fn test_execution_timeout() {
    let f = SandboxTestFixture::with_timeout(2).await;

    let resp = f
        .client
        .post(f.url("/execute/bash"))
        .json(&json!({ "command": "sleep 60", "chat_id": "timeout-test" }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["exit_code"], 124, "expected timeout exit code 124");
}

#[tokio::test]
async fn test_output_truncation() {
    let f = SandboxTestFixture::shared().await;

    // Generate >100KB of output
    let resp = f
        .client
        .post(f.url("/execute/bash"))
        .json(&json!({
            "command": "python3 -c \"print('x' * 200000)\"",
            "chat_id": "truncation-test"
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    let stdout = body["stdout"].as_str().unwrap();
    assert!(
        stdout.len() < 110_000,
        "expected output truncated to ~100KB, got {} bytes",
        stdout.len()
    );
    assert!(
        stdout.ends_with("... (output truncated)"),
        "expected truncation marker"
    );
}

#[tokio::test]
async fn test_long_output_keeps_the_exit_code() {
    let f = SandboxTestFixture::shared().await;

    let resp = f
        .client
        .post(f.url("/execute/bash"))
        .json(&json!({
            "command": "head -c 1000000000 /dev/zero; head -c 1000000000 /dev/zero >&2; exit 3",
            "chat_id": "long-output-test"
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["exit_code"], 3);
    for stream in ["stdout", "stderr"] {
        let text = body[stream].as_str().unwrap();
        assert!(text.len() < 110_000, "{stream} has {} bytes", text.len());
        assert!(text.ends_with("... (output truncated)"));
    }
}

async fn bash(f: &SandboxTestFixture, chat_id: &str, command: &str) -> String {
    let resp = f
        .client
        .post(f.url("/execute/bash"))
        .json(&json!({ "command": command, "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["exit_code"], 0, "{}", body["stderr"]);
    body["stdout"].as_str().unwrap().to_string()
}

#[tokio::test]
async fn test_git_output_does_not_fill_the_memory() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "git-output-test";

    // The first command creates the repository. git runs the hook after every later one.
    bash(&f, chat_id, "echo hello > small.txt").await;
    for hook in [
        "head -c 1000000000 /dev/zero >&2",
        r"head -c 100000000 /dev/zero | tr '\0' '\377' >&2; exit 1",
    ] {
        let install = format!(
            "cat > .git/hooks/pre-commit <<'EOF'\n#!/bin/sh\n{hook}\nEOF\nchmod +x .git/hooks/pre-commit"
        );
        bash(&f, chat_id, &install).await;
        assert_eq!(bash(&f, chat_id, "cat small.txt").await, "hello\n");
    }
}

#[tokio::test]
async fn test_files_that_cannot_be_loaded_as_text() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "huge-file-test";
    bash(
        &f,
        chat_id,
        "mkfifo pipe; truncate -s 2G big.bin; echo big.bin > .gitignore",
    )
    .await;

    for path in ["big.bin", "pipe"] {
        let read = json!({ "path": path, "start_line": 1, "end_line": 5, "chat_id": chat_id });
        let resp = f.client.post(f.url("/files/read")).json(&read);
        assert_eq!(resp.send().await.unwrap().status(), 400, "read {path}");

        let edit =
            json!({ "path": path, "old_string": "a", "new_string": "b", "chat_id": chat_id });
        let resp = f.client.post(f.url("/files/edit")).json(&edit);
        assert_eq!(resp.send().await.unwrap().status(), 400, "edit {path}");
    }

    let write = json!({ "path": "pipe", "content": "x", "chat_id": chat_id });
    let resp = f.client.post(f.url("/files/write")).json(&write);
    let resp = resp.timeout(Duration::from_secs(10)).send().await.unwrap();
    assert_eq!(resp.status(), 500);

    let write =
        json!({ "path": "long.txt", "content": "a long first version", "chat_id": chat_id });
    let shorter = json!({ "path": "long.txt", "content": "short", "chat_id": chat_id });
    for body in [write, shorter] {
        let resp = f.client.post(f.url("/files/write")).json(&body);
        assert_eq!(resp.send().await.unwrap().status(), 200);
    }
    assert_eq!(bash(&f, chat_id, "cat long.txt").await, "short");
}

#[tokio::test]
async fn test_large_files_are_read_and_downloaded_in_parallel() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "parallel-test";
    const SIZE: usize = 150_000_000;
    bash(
        &f,
        chat_id,
        &format!("head -c {SIZE} /dev/zero > video.bin; head -c 50000000 /dev/zero | tr '\\0' x > line.txt"),
    )
    .await;
    let stat = json!({ "path": "video.bin", "chat_id": chat_id });
    let resp = f.client.post(f.url("/files/stat")).json(&stat);
    let stat: Value = resp.send().await.unwrap().json().await.unwrap();
    let version = stat["version"].as_str().unwrap();

    let download = async |query: &[(&str, &str)]| {
        let resp = f.client.get(f.url("/files/download")).query(query);
        let mut resp = resp.send().await.unwrap();
        assert_eq!(resp.status(), 200);
        assert_eq!(resp.content_length(), Some(SIZE as u64));
        let mut received = 0;
        while let Some(chunk) = resp.chunk().await.unwrap() {
            received += chunk.len();
        }
        assert_eq!(received, SIZE);
    };
    let read = async || {
        let body =
            json!({ "path": "line.txt", "start_line": 1, "end_line": 1, "chat_id": chat_id });
        let resp = f.client.post(f.url("/files/read")).json(&body);
        assert_eq!(resp.send().await.unwrap().status(), 200);
    };
    let current = [("path", "video.bin"), ("chat_id", chat_id)];
    let pinned = [
        ("path", "video.bin"),
        ("chat_id", chat_id),
        ("version", version),
    ];
    download(&pinned).await;
    tokio::join!(
        download(&current),
        download(&current),
        download(&current),
        download(&current),
        read(),
        read(),
        read(),
        read(),
        read(),
        read(),
    );
}

#[tokio::test]
async fn test_a_disconnect_does_not_cut_off_an_edited_file() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "disconnect-edit-test";
    const SIZE: usize = 50_000_000;
    let create = format!("head -c {SIZE} /dev/zero | tr '\\0' x > big.txt; echo a >> big.txt");
    bash(&f, chat_id, &create).await;

    for wait in (20..200).step_by(15) {
        let edit =
            json!({ "path": "big.txt", "old_string": "a", "new_string": "a", "chat_id": chat_id });
        let resp = f.client.post(f.url("/files/edit")).json(&edit);
        let _ = resp.timeout(Duration::from_millis(wait)).send().await;
        tokio::time::sleep(Duration::from_millis(500)).await;
        let size = bash(&f, chat_id, "stat -c %s big.txt").await;
        assert_eq!(size.trim(), (SIZE + 2).to_string(), "after {wait} ms");
    }
}

#[tokio::test]
async fn test_preview_refuses_a_huge_document() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "huge-preview-test";
    bash(
        &f,
        chat_id,
        "truncate -s 3G x.docx; echo x.docx > .gitignore",
    )
    .await;
    let query = [("path", "x.docx"), ("chat_id", chat_id)];
    let resp = f.client.get(f.url("/files/preview-pdf")).query(&query);
    assert_eq!(resp.send().await.unwrap().status(), 400);
}

// ---------------------------------------------------------------------------
// File operation tests
// ---------------------------------------------------------------------------

#[tokio::test]
async fn test_file_write_read_roundtrip() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "file-roundtrip";

    // Write with nested path (parent dirs should be auto-created)
    let resp = f
        .client
        .post(f.url("/files/write"))
        .json(&json!({
            "path": "sub/dir/file.txt",
            "content": "hello world",
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);

    // Read it back
    let resp = f
        .client
        .post(f.url("/files/read"))
        .json(&json!({ "path": "sub/dir/file.txt", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["content"].as_str().unwrap(), "1 | hello world");
}

#[tokio::test]
async fn test_file_read_line_range() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "line-range";

    let content = "line1\nline2\nline3\nline4\nline5\n";
    f.client
        .post(f.url("/files/write"))
        .json(&json!({ "path": "lines.txt", "content": content, "chat_id": chat_id }))
        .send()
        .await
        .unwrap();

    let resp = f
        .client
        .post(f.url("/files/read"))
        .json(&json!({
            "path": "lines.txt",
            "chat_id": chat_id,
            "start_line": 2,
            "end_line": 4
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    let content = body["content"].as_str().unwrap();
    assert_eq!(content, "2 | line2\n3 | line3\n4 | line4");
}

#[tokio::test]
async fn test_file_edit_exact_match() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "file-edit-basic";

    f.client
        .post(f.url("/files/write"))
        .json(&json!({
            "path": "doc.md",
            "content": "# Title\n\nOld paragraph.\n\nAnother section.\n",
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();

    let resp = f
        .client
        .post(f.url("/files/edit"))
        .json(&json!({
            "path": "doc.md",
            "old_string": "Old paragraph.",
            "new_string": "New paragraph.",
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert!(body["content"].as_str().unwrap().contains("1 replacement"));

    let resp = f
        .client
        .post(f.url("/files/read"))
        .json(&json!({ "path": "doc.md", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    let body: Value = resp.json().await.unwrap();
    let content = body["content"].as_str().unwrap();
    assert!(content.contains("New paragraph."));
    assert!(!content.contains("Old paragraph."));
    assert!(content.contains("Another section."));
}

#[tokio::test]
async fn test_file_edit_errors() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "file-edit-errors";

    let content = "repeat\nrepeat\nunique\n";
    f.client
        .post(f.url("/files/write"))
        .json(&json!({ "path": "doc.txt", "content": content, "chat_id": chat_id }))
        .send()
        .await
        .unwrap();

    // No match
    let resp = f
        .client
        .post(f.url("/files/edit"))
        .json(&json!({
            "path": "doc.txt",
            "old_string": "does not exist",
            "new_string": "x",
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 400);

    // Ambiguous match without replace_all
    let resp = f
        .client
        .post(f.url("/files/edit"))
        .json(&json!({
            "path": "doc.txt",
            "old_string": "repeat",
            "new_string": "x",
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 400);
    let body: Value = resp.json().await.unwrap();
    assert!(body["detail"].as_str().unwrap().contains("2 locations"));

    // Empty old_string
    let resp = f
        .client
        .post(f.url("/files/edit"))
        .json(&json!({
            "path": "doc.txt",
            "old_string": "",
            "new_string": "x",
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 400);

    // Missing file
    let resp = f
        .client
        .post(f.url("/files/edit"))
        .json(&json!({
            "path": "missing.txt",
            "old_string": "a",
            "new_string": "b",
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);

    // File should be unchanged after all failures
    let resp = f
        .client
        .post(f.url("/files/read"))
        .json(&json!({ "path": "doc.txt", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    let body: Value = resp.json().await.unwrap();
    assert_eq!(
        body["content"].as_str().unwrap(),
        "1 | repeat\n2 | repeat\n3 | unique"
    );
}

#[tokio::test]
async fn test_file_edit_replace_all() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "file-edit-replace-all";

    f.client
        .post(f.url("/files/write"))
        .json(&json!({
            "path": "doc.txt",
            "content": "foo bar foo\nfoo\n",
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();

    let resp = f
        .client
        .post(f.url("/files/edit"))
        .json(&json!({
            "path": "doc.txt",
            "old_string": "foo",
            "new_string": "baz",
            "replace_all": true,
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert!(body["content"].as_str().unwrap().contains("3 replacements"));

    let resp = f
        .client
        .post(f.url("/files/read"))
        .json(&json!({ "path": "doc.txt", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    let body: Value = resp.json().await.unwrap();
    assert_eq!(
        body["content"].as_str().unwrap(),
        "1 | baz bar baz\n2 | baz"
    );
}

#[tokio::test]
async fn test_file_edit_binary_rejected() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "file-edit-binary";

    let raw_bytes: Vec<u8> = vec![0x00, 0xFF, 0xFE, 0x01];
    f.client
        .post(f.url("/files/write_binary"))
        .json(&json!({
            "path": "data.bin",
            "content_base64": BASE64.encode(&raw_bytes),
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();

    let resp = f
        .client
        .post(f.url("/files/edit"))
        .json(&json!({
            "path": "data.bin",
            "old_string": "x",
            "new_string": "y",
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 400);
    let body: Value = resp.json().await.unwrap();
    assert!(body["detail"].as_str().unwrap().contains("binary"));
}

#[tokio::test]
async fn test_binary_write_and_download() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "binary-test";

    let raw_bytes: Vec<u8> = vec![0x00, 0x01, 0x02, 0xFF, 0xFE, 0xFD];
    let b64 = BASE64.encode(&raw_bytes);

    f.client
        .post(f.url("/files/write_binary"))
        .json(&json!({ "path": "test.bin", "content_base64": b64, "chat_id": chat_id }))
        .send()
        .await
        .unwrap();

    let resp = f
        .client
        .get(f.url("/files/download"))
        .query(&[("path", "test.bin"), ("chat_id", chat_id)])
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), 200);
    assert_eq!(
        resp.headers()
            .get("access-control-allow-origin")
            .and_then(|v| v.to_str().ok()),
        Some("*"),
    );
    let downloaded = resp.bytes().await.unwrap();
    assert_eq!(downloaded.as_ref(), &raw_bytes);
}

#[tokio::test]
async fn test_file_stat() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "stat-test";

    f.client
        .post(f.url("/files/write"))
        .json(&json!({ "path": "exists.txt", "content": "data", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();

    // Existing file
    let resp = f
        .client
        .post(f.url("/files/stat"))
        .json(&json!({ "path": "exists.txt", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["exists"], true);
    assert!(body["size_bytes"].as_u64().unwrap() > 0);

    // Missing file
    let resp = f
        .client
        .post(f.url("/files/stat"))
        .json(&json!({ "path": "nope.txt", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["exists"], false);
}

// ---------------------------------------------------------------------------
// Versioning tests
// ---------------------------------------------------------------------------

#[tokio::test]
async fn test_versioning_write_edit_and_history() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "versioning-basic";

    f.client
        .post(f.url("/files/write"))
        .json(&json!({
            "path": "report.md",
            "content": "version one\n",
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();

    // stat exposes the version that present_artifact pins to
    let resp = f
        .client
        .post(f.url("/files/stat"))
        .json(&json!({ "path": "report.md", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    let body: Value = resp.json().await.unwrap();
    let v1 = body["version"]
        .as_str()
        .expect("stat should expose version")
        .to_string();
    assert!(!v1.is_empty());

    // edit_file creates a second version
    f.client
        .post(f.url("/files/edit"))
        .json(&json!({
            "path": "report.md",
            "old_string": "version one",
            "new_string": "version two",
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();

    let resp = f
        .client
        .post(f.url("/files/versions"))
        .json(&json!({ "path": "report.md", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let versions: Vec<Value> = resp.json().await.unwrap();
    assert_eq!(versions.len(), 2, "expected one commit per mutation");
    assert!(
        versions[0]["message"]
            .as_str()
            .unwrap()
            .starts_with("edit_file:")
    );
    assert!(
        versions[1]["message"]
            .as_str()
            .unwrap()
            .starts_with("write_file:")
    );
    assert!(versions[1]["timestamp"].as_str().is_some());
    assert_ne!(versions[0]["sha"], versions[1]["sha"]);

    // The version-1 sha still serves the original content (version pinning)
    let resp = f
        .client
        .get(f.url("/files/download"))
        .query(&[
            ("path", "report.md"),
            ("chat_id", chat_id),
            ("version", v1.as_str()),
        ])
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let bytes = resp.bytes().await.unwrap();
    assert_eq!(bytes.as_ref(), b"version one\n");

    // Default download keeps serving the latest content
    let resp = f
        .client
        .get(f.url("/files/download"))
        .query(&[("path", "report.md"), ("chat_id", chat_id)])
        .send()
        .await
        .unwrap();
    let bytes = resp.bytes().await.unwrap();
    assert_eq!(bytes.as_ref(), b"version two\n");
}

#[tokio::test]
async fn test_versioning_bash_writes_are_committed() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "versioning-bash";

    f.client
        .post(f.url("/execute/bash"))
        .json(&json!({
            "command": "echo from-bash > out.txt",
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();

    let resp = f
        .client
        .post(f.url("/files/versions"))
        .json(&json!({ "path": "out.txt", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let versions: Vec<Value> = resp.json().await.unwrap();
    assert!(!versions.is_empty(), "bash mutations should be committed");
    assert!(
        versions[0]["message"]
            .as_str()
            .unwrap()
            .starts_with("run_bash")
    );
}

#[tokio::test]
async fn test_versioning_binary_content_roundtrip() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "versioning-binary";

    let raw_bytes: Vec<u8> = vec![0x00, 0xFF, 0xFE, 0x01, 0x02];
    f.client
        .post(f.url("/files/write_binary"))
        .json(&json!({
            "path": "file.bin",
            "content_base64": BASE64.encode(&raw_bytes),
            "chat_id": chat_id
        }))
        .send()
        .await
        .unwrap();

    let resp = f
        .client
        .post(f.url("/files/stat"))
        .json(&json!({ "path": "file.bin", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    let body: Value = resp.json().await.unwrap();
    let v1 = body["version"].as_str().unwrap().to_string();

    let resp = f
        .client
        .get(f.url("/files/download"))
        .query(&[
            ("path", "file.bin"),
            ("chat_id", chat_id),
            ("version", v1.as_str()),
        ])
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let bytes = resp.bytes().await.unwrap();
    assert_eq!(bytes.as_ref(), &raw_bytes[..]);
}

#[tokio::test]
async fn test_versioning_errors() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "versioning-errors";

    // No history at all for an untouched chat
    let resp = f
        .client
        .post(f.url("/files/versions"))
        .json(&json!({ "path": "nope.txt", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);

    f.client
        .post(f.url("/files/write"))
        .json(&json!({ "path": "a.txt", "content": "x", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();

    // Unknown version ref
    let resp = f
        .client
        .get(f.url("/files/download"))
        .query(&[
            ("path", "a.txt"),
            ("chat_id", chat_id),
            ("version", "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"),
        ])
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);

    // Non-hex ref is rejected
    let resp = f
        .client
        .get(f.url("/files/download"))
        .query(&[
            ("path", "a.txt"),
            ("chat_id", chat_id),
            ("version", "; rm -rf"),
        ])
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);
}

// ---------------------------------------------------------------------------
// Security & isolation tests
// ---------------------------------------------------------------------------

#[tokio::test]
async fn test_path_traversal_blocked() {
    let f = SandboxTestFixture::shared().await;

    let resp = f
        .client
        .post(f.url("/files/write"))
        .json(&json!({
            "path": "../../../etc/passwd",
            "content": "hacked",
            "chat_id": "traversal-test"
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 400);

    let resp = f
        .client
        .post(f.url("/files/read"))
        .json(&json!({
            "path": "../../../etc/passwd",
            "chat_id": "traversal-test"
        }))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 400);
}

#[tokio::test]
async fn test_chat_isolation() {
    let f = SandboxTestFixture::shared().await;

    // Write a file in chat-a
    f.client
        .post(f.url("/files/write"))
        .json(&json!({
            "path": "secret.txt",
            "content": "chat-a-data",
            "chat_id": "chat-a"
        }))
        .send()
        .await
        .unwrap();

    // Try to read it from chat-b
    let resp = f
        .client
        .post(f.url("/files/read"))
        .json(&json!({ "path": "secret.txt", "chat_id": "chat-b" }))
        .send()
        .await
        .unwrap();
    assert_eq!(
        resp.status(),
        404,
        "chat-b should not be able to read chat-a's file"
    );
}

#[tokio::test]
async fn test_chats_do_not_share_temporary_files() {
    let f = SandboxTestFixture::shared().await;

    let dir = bash(&f, "temp-a", "echo hidden > $TMPDIR/note; echo $TMPDIR").await;
    let dir = dir.trim();
    assert_eq!(bash(&f, "temp-a", "cat $TMPDIR/note").await, "hidden\n");
    let read = format!("cat {dir}/note; ls {dir} /tmp /scratch/.tmp; echo x > {dir}/new; true");
    assert_eq!(bash(&f, "temp-b", &read).await, "");
    assert_eq!(bash(&f, "temp-a", "ls $TMPDIR").await, "note\n");

    for shared in ["/tmp", "/dev/shm", "/dev"] {
        let write = format!("echo hidden > {shared}/temp-a-note; true");
        bash(&f, "temp-a", &write).await;
        let read = format!("cat {shared}/temp-a-note; true");
        assert_eq!(bash(&f, "temp-a", &read).await, "", "{shared}");
        assert_eq!(bash(&f, "temp-b", &read).await, "", "{shared}");
    }
}

#[tokio::test]
async fn test_programs_work_with_their_own_temp_folder() {
    let f = SandboxTestFixture::shared().await;
    for command in [
        "cat <<< ok",
        "cat <(echo ok)",
        "echo ok | tee /dev/null",
        "head -c 4 /dev/urandom > /dev/null && echo ok",
        "python3 -c 'import tempfile; tempfile.NamedTemporaryFile().write(b\"x\"); print(\"ok\")'",
        "python3 -c 'import matplotlib.pyplot as p; p.plot([1]); p.savefig(\"a.png\"); print(\"ok\")'",
        "node -e 'require(\"fs\").mkdtempSync(require(\"os\").tmpdir() + \"/x\"); console.log(\"ok\")'",
        "echo hi > a.txt && soffice --headless --convert-to pdf a.txt > /dev/null && test -s a.pdf && echo ok",
    ] {
        assert_eq!(
            bash(&f, "temp-programs", command).await,
            "ok\n",
            "{command}"
        );
    }
}

#[tokio::test]
async fn test_landlock_blocks_write_to_readonly_paths() {
    let f = SandboxTestFixture::shared().await;

    let resp = f
        .client
        .post(f.url("/execute/bash"))
        .json(&json!({
            "command": "touch /usr/test_file",
            "chat_id": "landlock-write"
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_ne!(
        body["exit_code"], 0,
        "writing to /usr should fail under Landlock"
    );
}

#[tokio::test]
async fn test_landlock_blocks_read_outside_allowed() {
    let f = SandboxTestFixture::shared().await;

    let resp = f
        .client
        .post(f.url("/execute/bash"))
        .json(&json!({
            "command": "cat /root/.bashrc",
            "chat_id": "landlock-read"
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_ne!(
        body["exit_code"], 0,
        "reading from /root should fail under Landlock"
    );
}

#[tokio::test]
async fn test_landlock_allows_read_only_paths() {
    let f = SandboxTestFixture::shared().await;

    let resp = f
        .client
        .post(f.url("/execute/bash"))
        .json(&json!({
            "command": "ls /usr/bin > /dev/null",
            "chat_id": "landlock-readonly"
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(
        body["exit_code"], 0,
        "reading /usr/bin should succeed under Landlock"
    );
}

#[tokio::test]
async fn test_chat_dir_write_works() {
    let f = SandboxTestFixture::shared().await;

    let resp = f
        .client
        .post(f.url("/execute/bash"))
        .json(&json!({
            "command": "echo test > myfile && cat myfile",
            "chat_id": "landlock-chatdir"
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["exit_code"], 0);
    assert_eq!(body["stdout"].as_str().unwrap().trim(), "test");
}

#[tokio::test]
async fn test_code_cannot_open_network_sockets() {
    let f = SandboxTestFixture::shared().await;

    // The sandbox's own server listens on 8090, so without the block this connects.
    let code = r#"
import ctypes, socket, subprocess
for family in (socket.AF_INET, socket.AF_INET6, socket.AF_NETLINK, socket.AF_PACKET):
    for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM, socket.SOCK_RAW):
        try:
            socket.socket(family, kind)
            print("opened", family, kind)
        except PermissionError:
            pass
libc = ctypes.CDLL(None, use_errno=True)
if libc.syscall(425, 1, ctypes.create_string_buffer(120)) >= 0:
    print("opened io_uring")
try:
    socket.create_connection(("127.0.0.1", 8090), timeout=2)
    print("connected")
except OSError:
    pass
if subprocess.run(["curl", "-s", "-m", "2", "http://127.0.0.1:8090/health"]).returncode == 0:
    print("curl connected")
a, b = socket.socketpair()
a.sendall(b"ok")
print("unix", b.recv(2).decode())
"#;
    let resp = f
        .client
        .post(f.url("/execute/python"))
        .json(&json!({ "code": code, "chat_id": "no-network" }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), 200);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["stdout"].as_str().unwrap().trim(), "unix ok", "{body}");
}

/// The server runs git in the chat folder after each request, and user code controls `.git`.
#[tokio::test]
async fn test_git_hooks_and_config_have_no_network() {
    let f = SandboxTestFixture::shared().await;
    let chat_id = "git-hooks";
    let probe = "#!/bin/sh\nif curl -s -m 2 http://127.0.0.1:8090/health > /dev/null; \
                 then echo connected; else echo blocked; fi >> ";
    let code = format!(
        r#"
import os
os.makedirs(".git/hooks", exist_ok=True)
for path, out in ((".git/hooks/pre-commit", "hook.txt"), ("monitor.sh", "monitor.txt")):
    with open(path, "w") as f:
        f.write({probe:?} + os.path.abspath(out) + "\n")
    os.chmod(path, 0o755)
with open(".git/config", "a") as f:
    f.write("[core]\n\tfsmonitor = " + os.path.abspath("monitor.sh") + "\n")
"#
    );
    // The first request creates the repository, and the last one shows what the scripts wrote.
    for code in ["print(1)", &code, "print(2)"] {
        let resp = f
            .client
            .post(f.url("/execute/python"))
            .json(&json!({ "code": code, "chat_id": chat_id }))
            .send()
            .await
            .unwrap();
        assert_eq!(resp.status(), 200);
    }
    let resp = f
        .client
        .post(f.url("/execute/bash"))
        .json(&json!({ "command": "sort -u hook.txt; sort -u monitor.txt", "chat_id": chat_id }))
        .send()
        .await
        .unwrap();
    let body: Value = resp.json().await.unwrap();
    assert_eq!(
        body["stdout"].as_str().unwrap(),
        "blocked\nblocked\n",
        "{body}"
    );
}

#[tokio::test]
async fn test_office_files_convert_to_pdf() {
    let f = SandboxTestFixture::shared().await;
    let code = r#"
import docx, openpyxl, pptx
d = docx.Document(); d.add_paragraph("hello"); d.save("a.docx")
w = openpyxl.Workbook(); w.active["A1"] = "hello"; w.save("a.xlsx")
p = pptx.Presentation(); p.slides.add_slide(p.slide_layouts[0]); p.save("a.pptx")
"#;
    let resp = f
        .client
        .post(f.url("/execute/python"))
        .json(&json!({ "code": code, "chat_id": "preview" }))
        .send()
        .await
        .unwrap();
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["exit_code"], 0, "{body}");

    for path in ["a.docx", "a.xlsx", "a.pptx"] {
        let resp = f
            .client
            .get(f.url(&format!("/files/preview-pdf?chat_id=preview&path={path}")))
            .send()
            .await
            .unwrap();
        let status = resp.status();
        let bytes = resp.bytes().await.unwrap();
        assert!(
            status == 200 && bytes.starts_with(b"%PDF"),
            "{path}: {status} {}",
            String::from_utf8_lossy(&bytes[..bytes.len().min(300)])
        );
    }
}

#[tokio::test]
async fn test_write_does_not_follow_a_dangling_symlink() {
    let f = SandboxTestFixture::shared().await;
    let run = |command: &'static str| {
        f.client
            .post(f.url("/execute/bash"))
            .json(&json!({ "command": command, "chat_id": "dangling" }))
            .send()
    };
    run("ln -s /tmp/dangling-target link; ln -s /tmp/dangling-dir dir")
        .await
        .unwrap();
    for path in ["link", "dir/file"] {
        let resp = f
            .client
            .post(f.url("/files/write"))
            .json(&json!({ "path": path, "content": "x", "chat_id": "dangling" }))
            .send()
            .await
            .unwrap();
        assert_eq!(resp.status(), 400, "{path}");
    }
    let body: Value = run("ls /tmp | grep dangling")
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(body["stdout"].as_str().unwrap(), "", "{body}");
}
