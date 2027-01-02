//! Syncs against a real IMAP server and connector manager: what leaves the mailbox
//! has to leave the index.

mod common;

use anyhow::Result;
use common::{
    Fixture, MAIL_PASSWORD, OWNER, append, expunge, mark_deleted, reply_with_references,
    reply_without_references,
};
use omni_connector_sdk::SyncType;
use std::collections::BTreeMap;

/// The documents in the index after applying events in order: ID to content-bearing event.
fn apply(index: &mut BTreeMap<String, serde_json::Value>, events: &[serde_json::Value]) {
    for event in events {
        let id = event["document_id"]
            .as_str()
            .expect("document_id")
            .to_string();
        if event["type"] == "document_deleted" {
            index.remove(&id);
        } else {
            index.insert(id, event.clone());
        }
    }
}

/// Each document as `folder/message ids`.
fn documents(index: &BTreeMap<String, serde_json::Value>) -> Vec<String> {
    let mut documents: Vec<String> = index
        .values()
        .map(|event| {
            let attributes = &event["attributes"];
            format!(
                "{}/{}",
                attributes["folder"].as_str().expect("folder"),
                attributes["thread_id"].as_str().expect("thread_id")
            ) + &format!("x{}", attributes["message_count"])
        })
        .collect();
    documents.sort();
    documents
}

#[tokio::test]
async fn index_follows_the_mailbox() -> Result<()> {
    let fixture = Fixture::new().await?;
    let mut index = BTreeMap::new();
    let deny = ["Trash"];

    let mut mail = fixture.mailbox(OWNER).await?;
    for folder in [
        "Projects",
        "Old",
        "Trash/Sub",
        "Entw&APw-rfe",
        "Group/Child",
    ] {
        mail.create(folder).await?;
    }
    append(&mut mail, "INBOX", "root", &[]).await?;
    append(&mut mail, "INBOX", "reply", &["root"]).await?;
    append(&mut mail, "INBOX", "last", &["root", "reply"]).await?;
    append(&mut mail, "INBOX", "marked", &[]).await?;
    append(&mut mail, "Projects", "project", &[]).await?;
    append(&mut mail, "Old", "old", &[]).await?;
    append(&mut mail, "Trash/Sub", "trashed", &[]).await?;
    append(&mut mail, "Entw&APw-rfe", "draft", &[]).await?;
    append(&mut mail, "Entw&APw-rfe", "draft-reply", &["draft"]).await?;

    let events = fixture.sync(OWNER, &deny, SyncType::Full).await?;
    assert!(
        events
            .iter()
            .all(|e| e["permissions"]["users"] == serde_json::json!([OWNER]))
    );
    apply(&mut index, &events);
    assert_eq!(
        documents(&index),
        [
            "Entwürfe/<draft>x2",
            "INBOX/<marked>x1",
            "INBOX/<root>x3",
            "Old/<old>x1",
            "Projects/<project>x1",
        ]
    );

    // Checkpoints from before folder names were decoded don't say so. Only the folder
    // whose name was encoded is indexed again, and only once.
    sqlx::query(
        "UPDATE sources SET checkpoint = jsonb_set(checkpoint, '{folders}', \
           (SELECT jsonb_object_agg(key, value - 'folder_name_decoded') \
            FROM jsonb_each(checkpoint->'folders'))) \
         WHERE id = $1",
    )
    .bind(&fixture.source_id)
    .execute(fixture.test_env.db_pool.pool())
    .await?;
    let before = index.clone();
    let events = fixture.sync(OWNER, &deny, SyncType::Incremental).await?;
    assert_eq!(events.len(), 2, "one for each message: {events:?}");
    for event in &events {
        let id = event["document_id"].as_str().expect("document_id");
        assert_eq!(event["type"], "document_updated");
        assert_eq!(event["attributes"], before[id]["attributes"]);
        // The same content means that no embeddings are made again.
        assert_eq!(event["content_id"], before[id]["content_id"]);
    }
    let events = fixture.sync(OWNER, &deny, SyncType::Incremental).await?;
    assert!(events.is_empty(), "{events:?}");

    // Two messages of one thread go at once, another is marked but not yet removed, and
    // folders are renamed, deleted and excluded.
    mail.select("INBOX").await?;
    mark_deleted(&mut mail, "reply").await?;
    mark_deleted(&mut mail, "last").await?;
    expunge(&mut mail).await?;
    mark_deleted(&mut mail, "marked").await?;
    mail.rename("Projects", "Renamed").await?;
    mail.delete("Old").await?;
    let deny = ["Trash", "Entwürfe"];
    apply(
        &mut index,
        &fixture.sync(OWNER, &deny, SyncType::Incremental).await?,
    );
    assert_eq!(documents(&index), ["INBOX/<root>x1", "Renamed/<project>x1"]);

    // A sync with nothing new writes the checkpoint once, at the end, not once per folder.
    let mut db = fixture.test_env.admin_connection().await?;
    sqlx::raw_sql(
        "CREATE TABLE checkpoint_writes (run_id text);
         CREATE FUNCTION count_checkpoint_write() RETURNS trigger LANGUAGE plpgsql AS
         $$ BEGIN INSERT INTO checkpoint_writes VALUES (NEW.id); RETURN NEW; END $$;
         CREATE TRIGGER count_checkpoint_writes AFTER UPDATE OF checkpoint ON sync_runs
         FOR EACH ROW EXECUTE FUNCTION count_checkpoint_write();",
    )
    .execute(&mut db)
    .await?;
    apply(
        &mut index,
        &fixture.sync(OWNER, &deny, SyncType::Incremental).await?,
    );
    let writes: i64 = sqlx::query_scalar("SELECT count(*) FROM checkpoint_writes")
        .fetch_one(&mut db)
        .await?;
    assert_eq!(writes, 1);

    // A folder made again under the same name has a new UIDVALIDITY.
    mail.select("INBOX").await?;
    mail.delete("Renamed").await?;
    tokio::time::sleep(std::time::Duration::from_millis(1100)).await;
    mail.create("Renamed").await?;
    append(&mut mail, "Renamed", "fresh", &[]).await?;
    apply(
        &mut index,
        &fixture.sync(OWNER, &deny, SyncType::Incremental).await?,
    );
    assert_eq!(documents(&index), ["INBOX/<root>x1", "Renamed/<fresh>x1"]);

    // A full sync removes what is gone too.
    append(&mut mail, "INBOX", "short-lived", &[]).await?;
    apply(
        &mut index,
        &fixture.sync(OWNER, &deny, SyncType::Incremental).await?,
    );
    mail.select("INBOX").await?;
    mark_deleted(&mut mail, "short-lived").await?;
    expunge(&mut mail).await?;
    apply(
        &mut index,
        &fixture.sync(OWNER, &deny, SyncType::Full).await?,
    );
    assert_eq!(documents(&index), ["INBOX/<root>x1", "Renamed/<fresh>x1"]);

    // A reply is indexed before its parent, which is itself a reply to a message that
    // is not there. Both end up in one document.
    mail.create("Late").await?;
    mail.append("Late", None, None, reply_without_references("b", "a"))
        .await?;
    apply(
        &mut index,
        &fixture.sync(OWNER, &deny, SyncType::Full).await?,
    );
    mail.append("Late", None, None, reply_without_references("a", "missing"))
        .await?;
    apply(
        &mut index,
        &fixture.sync(OWNER, &deny, SyncType::Incremental).await?,
    );
    assert!(documents(&index).contains(&"Late/<missing>x2".to_string()));
    assert!(!documents(&index).contains(&"Late/<a>x1".to_string()));
    mail.delete("Late").await?;

    // A reply that names the missing parent in References keeps its own document.
    mail.create("Split").await?;
    mail.append("Split", None, None, reply_without_references("b", "a"))
        .await?;
    mail.append("Split", None, None, reply_with_references("c", "a"))
        .await?;
    apply(
        &mut index,
        &fixture.sync(OWNER, &deny, SyncType::Full).await?,
    );
    mail.append(
        "Split",
        None,
        None,
        reply_without_references("a", "missing"),
    )
    .await?;
    apply(
        &mut index,
        &fixture.sync(OWNER, &deny, SyncType::Incremental).await?,
    );
    assert!(documents(&index).contains(&"Split/<missing>x2".to_string()));
    assert!(
        documents(&index).contains(&"Split/<a>x1".to_string()),
        "{:?}",
        documents(&index)
    );
    mail.delete("Split").await?;

    // The source is pointed at another mailbox, whose UIDs overlap with the first.
    let other = "other@imaptest.local";
    let mut other_mail = fixture.mailbox(other).await?;
    append(&mut other_mail, "INBOX", "elsewhere", &[]).await?;
    apply(
        &mut index,
        &fixture.sync(other, &deny, SyncType::Incremental).await?,
    );
    assert_eq!(documents(&index), ["INBOX/<elsewhere>x1"]);

    assert_eq!(
        fixture.check_login(MAIL_PASSWORD).await?,
        serde_json::json!({ "authenticated": true })
    );
    assert_eq!(
        fixture.check_login("wrong").await?,
        serde_json::json!({ "authenticated": false, "reason": "login" })
    );

    Ok(())
}
