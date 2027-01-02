mod common;

use anyhow::Result;
use common::builders::{SOURCE_ID, make_confluence_page, make_confluence_space, test_credentials};
use common::{
    InterruptedSync, Synced, TestFixture, principals, run_sync, setup_test_fixture,
    without_checkpoint,
};
use omni_atlassian_connector::ConfluenceProcessor;
use omni_atlassian_connector::confluence::ConfluenceSyncResult;
use omni_atlassian_connector::models::{
    AtlassianSyncCheckpoint, ConfluenceAccessClass, ConfluenceContentParent, ConfluenceContentType,
    ConfluencePage, ConfluencePageStatus, ConfluencePermissionOperation,
    ConfluencePermissionPrincipal, ConfluenceSpacePermission, IndexedPage,
};
use omni_atlassian_connector::user_resolver::AtlassianProduct;
use std::collections::HashMap;

type IndexedPages = HashMap<String, IndexedPage>;

fn permission(principal_type: &str, id: &str, operation: &str) -> ConfluenceSpacePermission {
    ConfluenceSpacePermission {
        id: format!("{}-{}", operation, id),
        principal: ConfluencePermissionPrincipal {
            principal_type: principal_type.to_string(),
            id: id.to_string(),
        },
        operation: ConfluencePermissionOperation {
            key: operation.to_string(),
            target_type: "space".to_string(),
        },
    }
}

fn child_of(mut page: ConfluencePage, kind: ConfluenceContentType, id: &str) -> ConfluencePage {
    page.parent_id = Some(id.to_string());
    page.parent_type = Some(kind);
    page
}

/// Space DEV (100), which alice, bob and the group "devs" (carol, dave) can read.
async fn setup() -> Result<TestFixture> {
    let fixture = setup_test_fixture("confluence".to_string()).await?;
    let api = &fixture.mock_api;
    api.spaces
        .lock()
        .unwrap()
        .push(make_confluence_space("100", "DEV", "Development"));
    api.space_permissions.lock().unwrap().insert(
        "100".to_string(),
        vec![
            permission("user", "alice", "read"),
            permission("user", "bob", "read"),
            permission("group", "devs", "read"),
            permission("user", "erin", "write"),
        ],
    );
    api.add_group("devs", &["carol", "dave"]);
    Ok(fixture)
}

async fn sync(
    fixture: &TestFixture,
    indexed: &IndexedPages,
    reindex: bool,
) -> Result<(ConfluenceSyncResult, Synced)> {
    sync_with(fixture, indexed, None, reindex).await
}

async fn sync_with(
    fixture: &TestFixture,
    indexed: &IndexedPages,
    filters: Option<&[String]>,
    reindex: bool,
) -> Result<(ConfluenceSyncResult, Synced)> {
    run_sync(
        fixture,
        AtlassianProduct::Confluence,
        async |resolver, ctx, pending| {
            let processor = ConfluenceProcessor::new(
                fixture.mock_api.clone(),
                fixture.sdk_client.clone(),
                resolver,
            );
            Ok(processor
                .sync_spaces(
                    &test_credentials(),
                    ctx,
                    pending,
                    filters,
                    indexed.clone(),
                    reindex,
                )
                .await?
                .expect("not cancelled"))
        },
    )
    .await
}

const PAGE: &str = "confluence_page_100_1";
const CHILD: &str = "confluence_page_100_2";

#[tokio::test]
async fn first_sync_indexes_all_pages_and_later_ones_only_changes() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![
        make_confluence_page("1", "One", "100", 1),
        make_confluence_page("2", "Two", "100", 1),
    ];

    let (first, synced) = sync(&fixture, &HashMap::new(), false).await?;
    assert_eq!(first.pages_processed, 2);
    assert_eq!(synced.document_ids(), [PAGE, CHILD]);

    let (second, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert_eq!(second.pages_processed, 0);
    assert!(synced.document_ids().is_empty());

    api.pages.lock().unwrap()[1].version.number = 2;
    let (third, synced) = sync(&fixture, &second.indexed_pages, false).await?;
    assert_eq!(synced.document_ids(), [CHILD]);

    let (_, synced) = sync(&fixture, &third.indexed_pages, true).await?;
    assert_eq!(synced.document_ids(), [PAGE, CHILD]);
    Ok(())
}

#[tokio::test]
async fn pages_are_readable_by_space_readers() -> Result<()> {
    let fixture = setup().await?;
    *fixture.mock_api.pages.lock().unwrap() = vec![make_confluence_page("1", "One", "100", 1)];

    let (_, synced) = sync(&fixture, &HashMap::new(), true).await?;

    assert!(!synced.is_public(PAGE));
    assert_eq!(synced.readers(PAGE), ["alice", "bob", "carol", "dave"]);
    assert_eq!(
        synced.group_names(PAGE),
        [format!("atlassian-group:{}:devs", SOURCE_ID)]
    );
    Ok(())
}

#[tokio::test]
async fn pages_of_a_space_that_is_no_longer_synced_are_removed() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let ops = make_confluence_space("200", "OPS", "Operations");
    api.spaces.lock().unwrap().push(ops);
    api.space_permissions
        .lock()
        .unwrap()
        .insert("200".to_string(), vec![permission("user", "erin", "read")]);
    *api.pages.lock().unwrap() = vec![
        make_confluence_page("1", "One", "100", 1),
        make_confluence_page("21", "Ops", "200", 1),
    ];
    let (first, _) = sync(&fixture, &HashMap::new(), false).await?;

    let filters = ["OPS".to_string()];
    let (_, synced) = sync_with(&fixture, &first.indexed_pages, Some(&filters), false).await?;
    assert_eq!(synced.deleted, [PAGE]);

    // Space 200 is missing from the list, but its page still opens at first.
    api.spaces.lock().unwrap().pop();
    let (second, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert!(synced.deleted.is_empty());
    api.pages.lock().unwrap().pop();
    let (_, synced) = sync(&fixture, &second.indexed_pages, false).await?;
    assert_eq!(synced.deleted, ["confluence_page_200_21"]);

    api.spaces.lock().unwrap().clear();
    assert!(sync(&fixture, &first.indexed_pages, false).await.is_err());
    Ok(())
}

#[tokio::test]
async fn only_anonymous_access_makes_pages_public() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![make_confluence_page("1", "One", "100", 1)];

    let add = |kind: &str| {
        let mut permissions = api.space_permissions.lock().unwrap();
        permissions
            .get_mut("100")
            .unwrap()
            .push(permission(kind, "someone", "read"));
    };
    add("unknown_user");
    let (_, synced) = sync(&fixture, &HashMap::new(), true).await?;
    assert!(!synced.is_public(PAGE));

    add("anonymous");
    let (_, synced) = sync(&fixture, &HashMap::new(), true).await?;
    assert!(synced.is_public(PAGE));
    Ok(())
}

#[tokio::test]
async fn access_classes_cover_the_groups_that_give_access() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    api.add_group("all-users", &["frank", "grace", "heidi"]);
    api.add_group("admins", &["heidi"]);
    api.access_groups.lock().unwrap().extend([
        (
            ConfluenceAccessClass::LicensedUsers,
            vec!["all-users".to_string()],
        ),
        (
            ConfluenceAccessClass::ProductAdmins,
            vec!["admins".to_string()],
        ),
    ]);
    for (id, class) in [
        ("200", "ALL_LICENSED_USERS"),
        ("300", "ALL_PRODUCT_ADMINS"),
        ("400", "SOMETHING_NEW"),
    ] {
        api.spaces
            .lock()
            .unwrap()
            .push(make_confluence_space(id, id, id));
        api.space_permissions.lock().unwrap().insert(
            id.to_string(),
            vec![permission("access-class", class, "read")],
        );
    }
    *api.pages.lock().unwrap() = vec![
        make_confluence_page("1", "One", "100", 1),
        make_confluence_page("21", "Open", "200", 1),
        make_confluence_page("31", "Admins", "300", 1),
        make_confluence_page("41", "New", "400", 1),
    ];

    api.fail("get_confluence_access_groups:admin");
    let (_, synced) = sync(&fixture, &HashMap::new(), true).await?;
    assert_eq!(synced.document_ids(), [PAGE, "confluence_page_200_21"]);

    api.recover();
    let (_, synced) = sync(&fixture, &HashMap::new(), true).await?;
    assert_eq!(
        synced.document_ids(),
        [PAGE, "confluence_page_200_21", "confluence_page_300_31"]
    );
    assert!(!synced.is_public("confluence_page_200_21"));
    assert_eq!(
        synced.readers("confluence_page_200_21"),
        ["frank", "grace", "heidi"]
    );
    assert_eq!(synced.readers("confluence_page_300_31"), ["heidi"]);
    Ok(())
}

#[tokio::test]
async fn space_with_unknown_readers_waits_while_others_sync() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    for (id, key) in [("200", "OPS"), ("300", "NEW")] {
        let space = make_confluence_space(id, key, key);
        api.spaces.lock().unwrap().insert(0, space);
    }
    *api.pages.lock().unwrap() = vec![
        make_confluence_page("1", "One", "100", 1),
        make_confluence_page("21", "Ops", "200", 1),
        make_confluence_page("31", "New", "300", 1),
    ];
    api.space_permissions
        .lock()
        .unwrap()
        .insert("200".to_string(), vec![permission("user", "erin", "read")]);
    api.fail("get_confluence_space_permissions:200");

    // Space 300 lists no readers at all.
    let (result, synced) = sync(&fixture, &HashMap::new(), false).await?;
    assert_eq!(synced.document_ids(), [PAGE]);

    api.recover();
    let (_, synced) = sync(&fixture, &result.indexed_pages, false).await?;
    assert_eq!(synced.document_ids(), ["confluence_page_200_21"]);
    assert_eq!(synced.readers("confluence_page_200_21"), ["erin"]);
    Ok(())
}

#[tokio::test]
async fn sync_fails_if_no_space_can_be_read() -> Result<()> {
    let fixture = setup().await?;
    fixture.mock_api.fail("get_confluence_space_permissions");
    assert!(sync(&fixture, &HashMap::new(), false).await.is_err());
    Ok(())
}

#[tokio::test]
async fn unresolved_emails_leave_the_space_for_the_next_sync() -> Result<()> {
    let fixture = setup().await?;
    *fixture.mock_api.pages.lock().unwrap() = vec![make_confluence_page("1", "One", "100", 1)];
    fixture.mock_api.fail("get_confluence_users_bulk");
    assert!(sync(&fixture, &HashMap::new(), false).await.is_err());
    Ok(())
}

#[tokio::test]
async fn restricted_page_needs_both_restriction_and_space_access() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![make_confluence_page("1", "One", "100", 1)];
    // erin is on the page's list but can't open the space.
    api.add_group("leads", &["carol", "erin"]);
    api.restrict("1", principals(&["alice", "erin"], &["leads"]));

    let (_, synced) = sync(&fixture, &HashMap::new(), true).await?;

    assert!(!synced.is_public(PAGE));
    assert_eq!(synced.readers(PAGE), ["alice", "carol"]);
    assert_eq!(
        synced.group_names(PAGE),
        [format!("confluence-viewers:{}:1", SOURCE_ID)]
    );
    Ok(())
}

#[tokio::test]
async fn restricted_page_in_an_anonymous_space_is_not_public() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![make_confluence_page("1", "One", "100", 1)];
    api.space_permissions.lock().unwrap().insert(
        "100".to_string(),
        vec![permission("anonymous", "anonymous", "read")],
    );
    api.restrict("1", principals(&["erin"], &[]));

    let (_, synced) = sync(&fixture, &HashMap::new(), true).await?;

    assert!(!synced.is_public(PAGE));
    assert_eq!(synced.readers(PAGE), ["erin"]);
    Ok(())
}

#[tokio::test]
async fn page_inherits_restrictions_of_everything_above_it() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let folder = ConfluenceContentType::Folder;
    let page = ConfluenceContentType::Page;
    *api.pages.lock().unwrap() = vec![
        child_of(make_confluence_page("1", "One", "100", 1), folder, "50"),
        child_of(make_confluence_page("2", "Two", "100", 1), page, "1"),
        child_of(make_confluence_page("3", "Three", "100", 1), page, "2"),
    ];
    let top = ConfluenceContentParent {
        parent_id: None,
        parent_type: None,
    };
    api.content_parents
        .lock()
        .unwrap()
        .insert("50".to_string(), top);
    api.restrict("50", principals(&["alice", "bob"], &[]));
    api.restrict("2", principals(&["bob"], &["devs"]));

    let (_, synced) = sync(&fixture, &HashMap::new(), true).await?;

    assert_eq!(synced.readers(PAGE), ["alice", "bob"]);
    assert_eq!(synced.readers(CHILD), ["bob"]);
    assert_eq!(synced.readers("confluence_page_100_3"), ["bob"]);
    Ok(())
}

#[tokio::test]
async fn restricting_a_parent_updates_its_unchanged_children() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let page = ConfluenceContentType::Page;
    *api.pages.lock().unwrap() = vec![
        make_confluence_page("1", "One", "100", 1),
        child_of(make_confluence_page("2", "Two", "100", 1), page, "1"),
        make_confluence_page("3", "Three", "100", 1),
    ];
    let (first, _) = sync(&fixture, &HashMap::new(), true).await?;

    api.restrict("1", principals(&["alice"], &[]));
    let (second, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert_eq!(synced.document_ids(), [PAGE, CHILD]);
    assert_eq!(synced.readers(CHILD), ["alice"]);

    // A new name on the list only changes the group.
    api.restrict("1", principals(&["alice", "bob"], &[]));
    let (third, synced) = sync(&fixture, &second.indexed_pages, false).await?;
    assert!(synced.document_ids().is_empty());
    let group = format!("confluence-viewers:{}:1", SOURCE_ID);
    assert_eq!(synced.members(&group), ["alice", "bob"]);

    api.restrictions.lock().unwrap().clear();
    let (_, synced) = sync(&fixture, &third.indexed_pages, false).await?;
    assert_eq!(synced.readers(CHILD), ["alice", "bob", "carol", "dave"]);
    Ok(())
}

#[tokio::test]
async fn changes_sent_by_an_unfinished_sync_can_be_undone() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let page = make_confluence_page("1", "One", "100", 1);
    *api.pages.lock().unwrap() = vec![page.clone()];
    let (first, synced) = sync(&fixture, &HashMap::new(), false).await?;
    let readers: Vec<String> = synced.readers(PAGE).iter().map(|r| r.to_string()).collect();

    let (_, synced) = without_checkpoint(&fixture, async || {
        api.restrict("1", principals(&["alice"], &[]));
        sync(&fixture, &first.indexed_pages, false).await
    })
    .await?;
    assert_eq!(synced.document_ids(), [PAGE]);
    api.restrictions.lock().unwrap().clear();
    let (second, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert_eq!(synced.readers(PAGE), readers);

    let (_, synced) = without_checkpoint(&fixture, async || {
        api.pages.lock().unwrap().clear();
        sync(&fixture, &second.indexed_pages, false).await
    })
    .await?;
    assert_eq!(synced.deleted, [PAGE]);
    api.pages.lock().unwrap().push(page);
    let (third, synced) = sync(&fixture, &second.indexed_pages, false).await?;
    assert_eq!(synced.document_ids(), [PAGE]);

    let mut indexed = third.indexed_pages;
    for _ in 0..3 {
        let (next, synced) = sync(&fixture, &indexed, false).await?;
        assert!(synced.document_ids().is_empty());
        indexed = next.indexed_pages;
    }
    Ok(())
}

#[tokio::test]
async fn pages_added_by_an_unfinished_sync_are_removed_once_gone() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![make_confluence_page("1", "One", "100", 1)];
    let (first, _) = sync(&fixture, &HashMap::new(), false).await?;

    for indexed in [HashMap::new(), first.indexed_pages] {
        let second = make_confluence_page("2", "Two", "100", 1);
        api.pages.lock().unwrap().push(second);
        let (_, synced) =
            without_checkpoint(&fixture, async || sync(&fixture, &indexed, false).await).await?;
        assert!(synced.document_ids().contains(&CHILD));

        api.pages.lock().unwrap().truncate(1);
        let (last, synced) = sync(&fixture, &indexed, false).await?;
        assert_eq!(synced.deleted, [CHILD]);
        let (_, synced) = sync(&fixture, &last.indexed_pages, false).await?;
        assert!(synced.deleted.is_empty());
    }
    Ok(())
}

#[tokio::test]
async fn people_without_access_to_confluence_are_left_out() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![
        make_confluence_page("1", "One", "100", 1),
        make_confluence_page("2", "Two", "100", 1),
    ];
    api.restrict("2", principals(&["alice", "bob"], &[]));
    api.without_app
        .lock()
        .unwrap()
        .extend(["alice", "carol"].map(String::from));
    let (_, synced) = sync(&fixture, &HashMap::new(), false).await?;
    assert_eq!(synced.readers(PAGE), ["bob", "dave"]);
    assert_eq!(synced.readers(CHILD), ["bob"]);
    Ok(())
}

#[tokio::test]
async fn text_and_authors_are_read_only_for_pages_that_changed() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = (1..=60)
        .map(|n| make_confluence_page(&n.to_string(), "Page", "100", 1))
        .collect();
    let (first, synced) = sync(&fixture, &HashMap::new(), false).await?;
    assert_eq!(synced.document_ids().len(), 60);
    let batches = api.get_calls_for("get_confluence_pages_with_body");
    let sizes: Vec<usize> = batches.iter().map(|call| call.args.len()).collect();
    assert_eq!(sizes, [50, 10]);

    api.calls.lock().unwrap().clear();
    let mut pages = api.pages.lock().unwrap();
    pages[0].version.number = 2;
    pages[0].author_id = "frank".to_string();
    drop(pages);
    sync(&fixture, &first.indexed_pages, false).await?;
    let read = api.get_calls_for("get_confluence_pages_with_body");
    assert_eq!(read.len(), 1);
    assert_eq!(read[0].args, ["1"]);
    let people = api.get_calls_for("get_confluence_users_bulk");
    assert!(
        !people
            .iter()
            .any(|call| call.args.contains(&"user123".to_string()))
    );
    Ok(())
}

#[tokio::test]
async fn page_whose_text_cant_be_read_waits_while_others_sync() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![
        make_confluence_page("1", "One", "100", 1),
        make_confluence_page("2", "Two", "100", 1),
    ];
    api.fail("get_confluence_pages_with_body");
    api.fail("get_confluence_page_by_id:1");
    let (first, synced) = sync(&fixture, &HashMap::new(), false).await?;
    assert_eq!(synced.document_ids(), [CHILD]);

    api.recover();
    let (second, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert_eq!(synced.document_ids(), [PAGE]);

    // An edit alone leaves the page as it was. It can't stay once its readers
    // are others.
    api.fail("get_confluence_pages_with_body");
    api.fail("get_confluence_page_by_id:1");
    api.pages.lock().unwrap()[0].version.number = 2;
    let (third, synced) = sync(&fixture, &second.indexed_pages, false).await?;
    assert!(synced.document_ids().is_empty());
    assert!(synced.deleted.is_empty());
    api.restrict("1", principals(&["alice"], &[]));
    let (fourth, synced) = sync(&fixture, &third.indexed_pages, false).await?;
    assert_eq!(synced.deleted, [PAGE]);

    api.recover();
    let (_, synced) = sync(&fixture, &fourth.indexed_pages, false).await?;
    assert_eq!(synced.readers(PAGE), ["alice"]);
    Ok(())
}

#[tokio::test]
async fn page_edited_during_the_sync_waits_for_the_next_one() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![
        make_confluence_page("1", "One", "100", 1),
        make_confluence_page("2", "Two", "100", 1),
    ];
    api.edited_during_sync
        .lock()
        .unwrap()
        .insert("1".to_string());
    let (first, synced) = sync(&fixture, &HashMap::new(), false).await?;
    assert_eq!(synced.document_ids(), [CHILD]);

    api.edited_during_sync.lock().unwrap().clear();
    let (second, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert_eq!(synced.document_ids(), [PAGE]);

    // Its readers changed too, so it is removed until then.
    api.edited_during_sync
        .lock()
        .unwrap()
        .insert("1".to_string());
    api.restrict("1", principals(&["alice"], &[]));
    let (third, synced) = sync(&fixture, &second.indexed_pages, false).await?;
    assert!(synced.document_ids().is_empty());
    assert_eq!(synced.deleted, [PAGE]);
    api.edited_during_sync.lock().unwrap().clear();
    let (_, synced) = sync(&fixture, &third.indexed_pages, false).await?;
    assert_eq!(synced.readers(PAGE), ["alice"]);
    Ok(())
}

#[tokio::test]
async fn outage_keeps_what_was_sent_and_removes_changed_pages() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = (1..=160)
        .map(|n| make_confluence_page(&n.to_string(), "Page", "100", 1))
        .collect();
    let (first, _) = sync(&fixture, &HashMap::new(), false).await?;

    // The first batch can be read, the next two can't. Page 160 is in the last
    // one, which isn't tried.
    for page in api.pages.lock().unwrap().iter_mut() {
        page.version.number = 2;
    }
    api.restrict("160", principals(&["alice"], &[]));
    for n in [51, 101] {
        api.fail(&format!("get_confluence_pages_with_body:{}", n));
    }
    for n in 51..=150 {
        api.fail(&format!("get_confluence_page_by_id:{}", n));
    }
    // Page 155 is gone.
    api.pages.lock().unwrap().retain(|page| page.id != "155");
    api.calls.lock().unwrap().clear();
    let (second, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert_eq!(api.get_calls_for("get_confluence_page_by_id").len(), 21);
    assert_eq!(synced.document_ids().len(), 50);
    assert_eq!(
        synced.deleted,
        ["confluence_page_100_160", "confluence_page_100_155"]
    );

    api.recover();
    let (third, synced) = sync(&fixture, &second.indexed_pages, false).await?;
    assert_eq!(synced.document_ids().len(), 109);
    assert_eq!(synced.readers("confluence_page_100_160"), ["alice"]);

    // The sync also completes if it only sent pages.
    for page in api.pages.lock().unwrap().iter_mut() {
        page.version.number = 3;
    }
    for n in [51, 101] {
        api.fail(&format!("get_confluence_pages_with_body:{}", n));
    }
    api.fail("get_confluence_page_by_id");
    let (_, synced) = sync(&fixture, &third.indexed_pages, false).await?;
    assert_eq!(synced.document_ids().len(), 50);
    assert!(synced.deleted.is_empty());
    Ok(())
}

#[tokio::test]
async fn outage_removes_only_pages_with_other_readers() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = (1..=110)
        .map(|n| make_confluence_page(&n.to_string(), "Page", "100", 1))
        .collect();
    let (first, _) = sync(&fixture, &HashMap::new(), false).await?;

    for page in api.pages.lock().unwrap().iter_mut() {
        page.version.number = 2;
    }
    api.restrict("1", principals(&["alice"], &[]));
    api.fail("get_confluence_pages_with_body");
    api.fail("get_confluence_page_by_id");
    let (second, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert_eq!(synced.deleted, [PAGE]);
    // Now that nothing is left to remove, the sync fails.
    assert!(sync(&fixture, &second.indexed_pages, false).await.is_err());
    Ok(())
}

#[tokio::test]
async fn sync_fails_each_time_until_some_pages_can_be_read() -> Result<()> {
    for page_count in [12, 110] {
        let fixture = setup().await?;
        let api = &fixture.mock_api;
        *api.pages.lock().unwrap() = (1..=page_count)
            .map(|n| make_confluence_page(&n.to_string(), "Page", "100", 1))
            .collect();
        api.fail("get_confluence_pages_with_body");
        api.fail("get_confluence_page_by_id");
        for _ in 0..3 {
            assert!(sync(&fixture, &HashMap::new(), false).await.is_err());
        }
        api.recover();
        let (_, synced) = sync(&fixture, &HashMap::new(), false).await?;
        assert_eq!(synced.document_ids().len(), page_count);
    }
    Ok(())
}

#[tokio::test]
async fn long_outage_leaves_unchanged_pages_alone() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let pages = |count: u32| {
        (1..=count)
            .map(|n| make_confluence_page(&n.to_string(), "Page", "100", 1))
            .collect()
    };
    *api.pages.lock().unwrap() = pages(20);
    let (first, _) = sync(&fixture, &HashMap::new(), false).await?;

    *api.pages.lock().unwrap() = pages(32);
    api.fail("get_confluence_pages_with_body");
    api.fail("get_confluence_page_by_id");
    for _ in 0..4 {
        let synced = sync(&fixture, &first.indexed_pages, false).await;
        assert!(synced.is_err());
    }
    api.recover();
    let (_, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert_eq!(synced.document_ids().len(), 12);
    for n in 1..=20 {
        let id = format!("confluence_page_100_{}", n);
        assert!(!synced.deleted.contains(&id), "{id}");
    }
    Ok(())
}

#[tokio::test]
async fn outage_after_a_page_became_empty_leaves_the_others_alone() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = (1..=50)
        .map(|n| make_confluence_page(&n.to_string(), "Page", "100", 1))
        .collect();
    let (first, _) = sync(&fixture, &HashMap::new(), false).await?;
    let mut indexed = first.indexed_pages;
    indexed.get_mut("100:1").unwrap().access = None;

    // The first batch has only empty pages. The next two can't be read.
    {
        let mut pages = api.pages.lock().unwrap();
        pages.extend((51..=160).map(|n| make_confluence_page(&n.to_string(), "Page", "100", 1)));
        for page in pages.iter_mut() {
            let n: u32 = page.id.parse()?;
            if n == 1 || (51..=99).contains(&n) {
                page.body = None;
            }
        }
    }
    for n in [100, 150] {
        api.fail(&format!("get_confluence_pages_with_body:{}", n));
    }
    for n in 100..=160 {
        api.fail(&format!("get_confluence_page_by_id:{}", n));
    }
    assert!(sync(&fixture, &indexed, false).await.is_err());
    api.recover();

    api.fail("get_confluence_pages_with_body");
    api.fail("get_confluence_page_by_id");
    assert!(sync(&fixture, &indexed, false).await.is_err());
    api.recover();
    let (_, synced) = sync(&fixture, &indexed, false).await?;
    for n in 2..=50 {
        let id = format!("confluence_page_100_{}", n);
        assert!(!synced.deleted.contains(&id), "{id}");
        assert!(!synced.document_ids().contains(&id.as_str()), "{id}");
    }
    Ok(())
}

#[tokio::test]
async fn broken_pages_next_to_each_other_dont_hold_back_the_others() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = (1..=60)
        .map(|n| make_confluence_page(&n.to_string(), "Page", "100", 1))
        .collect();
    api.fail("get_confluence_pages_with_body:1");
    for n in 3..=8 {
        api.fail(&format!("get_confluence_page_by_id:{}", n));
    }
    let (_, synced) = sync(&fixture, &HashMap::new(), false).await?;
    assert_eq!(synced.document_ids().len(), 54);
    Ok(())
}

#[tokio::test]
async fn sync_fails_if_who_uses_confluence_is_unknown() -> Result<()> {
    let fixture = setup().await?;
    fixture.mock_api.fail("get_confluence_access_groups");
    let error = sync(&fixture, &HashMap::new(), false).await.err();
    assert!(format!("{:#}", error.unwrap()).contains("Who can use Confluence"));
    Ok(())
}

#[tokio::test]
async fn page_with_unreadable_restrictions_is_retried() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let whiteboard = ConfluenceContentType::Whiteboard;
    *api.pages.lock().unwrap() = vec![
        make_confluence_page("1", "One", "100", 1),
        make_confluence_page("2", "Two", "100", 1),
        child_of(
            make_confluence_page("3", "Three", "100", 1),
            whiteboard,
            "60",
        ),
    ];
    // Restrictions are then read one by one, which fails for page 1. The
    // parent of page 3 can't be found.
    api.fail("get_confluence_space_page_viewers");
    api.fail("get_confluence_content_viewers:1");

    let (first, synced) = sync(&fixture, &HashMap::new(), false).await?;
    assert_eq!(synced.document_ids(), [CHILD]);

    api.recover();
    api.restrict("1", principals(&["bob"], &[]));
    let (_, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert_eq!(synced.document_ids(), [PAGE]);
    assert_eq!(synced.readers(PAGE), ["bob"]);
    Ok(())
}

#[tokio::test]
async fn group_with_unreadable_members_keeps_its_stored_ones() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![make_confluence_page("1", "One", "100", 1)];
    api.restrict("1", principals(&["alice"], &["devs"]));
    api.fail("get_confluence_group_members:devs");

    let (_, synced) = sync(&fixture, &HashMap::new(), false).await?;

    assert_eq!(synced.document_ids(), [PAGE]);
    assert!(synced.memberships.is_empty());
    Ok(())
}

#[tokio::test]
async fn pages_indexed_by_an_older_release_are_sent_again() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![make_confluence_page("1", "One", "100", 1)];
    api.restrict("1", principals(&["bob"], &[]));
    let checkpoint: AtlassianSyncCheckpoint = serde_json::from_value(serde_json::json!({
        "last_successful_sync_at": "2026-12-01T00:00:00Z",
        "confluence_page_versions": {"100:1": 1, "100:9": 4},
    }))?;

    let (result, synced) = sync(&fixture, &checkpoint.indexed_pages(), false).await?;
    assert_eq!(synced.readers(PAGE), ["bob"]);
    assert_eq!(synced.deleted, ["confluence_page_100_9"]);

    let saved = serde_json::to_value(AtlassianSyncCheckpoint {
        confluence_pages: result.indexed_pages,
        ..Default::default()
    })?;
    let restored: AtlassianSyncCheckpoint = serde_json::from_value(saved)?;
    let (_, synced) = sync(&fixture, &restored.indexed_pages(), false).await?;
    assert!(synced.document_ids().is_empty());
    Ok(())
}

#[tokio::test]
async fn missing_pages_are_removed_once_confirmed() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![
        make_confluence_page("1", "One", "100", 1),
        make_confluence_page("2", "Two", "100", 1),
    ];
    let (first, _) = sync(&fixture, &HashMap::new(), false).await?;

    api.pages.lock().unwrap().remove(1);
    api.fail("get_confluence_page_by_id:2");
    let (second, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert!(synced.deleted.is_empty());

    api.recover();
    let (third, synced) = sync(&fixture, &second.indexed_pages, false).await?;
    assert_eq!(synced.deleted, [CHILD]);

    let (_, synced) = sync(&fixture, &third.indexed_pages, false).await?;
    assert!(synced.deleted.is_empty());
    Ok(())
}

#[tokio::test]
async fn archived_pages_keep_their_permissions_current() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![
        make_confluence_page("1", "One", "100", 1),
        make_confluence_page("2", "Two", "100", 1),
    ];
    api.pages.lock().unwrap()[1].status = ConfluencePageStatus::Archived;
    let (first, synced) = sync(&fixture, &HashMap::new(), false).await?;
    assert_eq!(synced.document_ids(), [PAGE]);

    api.pages.lock().unwrap()[0].status = ConfluencePageStatus::Archived;
    api.restrict("1", principals(&["alice"], &[]));
    let (_, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert_eq!(synced.readers(PAGE), ["alice"]);
    Ok(())
}

#[tokio::test]
async fn archived_page_returns_after_it_had_to_be_removed() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    *api.pages.lock().unwrap() = vec![make_confluence_page("1", "One", "100", 1)];
    let (first, _) = sync(&fixture, &HashMap::new(), false).await?;

    api.pages.lock().unwrap()[0].status = ConfluencePageStatus::Archived;
    api.restrict("1", principals(&["alice"], &[]));
    api.fail("get_confluence_pages_with_body");
    api.fail("get_confluence_page_by_id");
    let (second, synced) = sync(&fixture, &first.indexed_pages, false).await?;
    assert_eq!(synced.deleted, [PAGE]);

    api.recover();
    let (_, synced) = sync(&fixture, &second.indexed_pages, false).await?;
    assert_eq!(synced.readers(PAGE), ["alice"]);
    Ok(())
}

#[tokio::test]
async fn interrupted_first_sync_continues_after_its_finished_spaces() -> Result<()> {
    let fixture = setup().await?;
    let api = &fixture.mock_api;
    let space = make_confluence_space("200", "OPS", "Ops");
    api.spaces.lock().unwrap().push(space);
    api.space_permissions
        .lock()
        .unwrap()
        .insert("200".to_string(), vec![permission("user", "erin", "read")]);
    *api.pages.lock().unwrap() = vec![
        make_confluence_page("1", "One", "100", 1),
        make_confluence_page("21", "Ops", "200", 1),
    ];
    let run = InterruptedSync::start(&fixture, AtlassianProduct::Confluence).await?;
    let attempt = async || {
        run.attempt(&fixture, async |resolver, ctx, pending, checkpoint| {
            ConfluenceProcessor::new(
                fixture.mock_api.clone(),
                fixture.sdk_client.clone(),
                resolver,
            )
            .sync_spaces(
                &test_credentials(),
                ctx,
                pending,
                None,
                checkpoint.indexed_pages(),
                false,
            )
            .await?;
            Ok(())
        })
        .await
    };

    api.fail("get_confluence_pages:200");
    let (saved, sent) = attempt().await?;
    assert_eq!(sent, [PAGE]);
    assert_eq!(saved.confluence_pages.len(), 1);

    api.recover();
    let (_, sent) = attempt().await?;
    assert_eq!(sent, ["confluence_page_200_21"]);
    Ok(())
}

#[tokio::test]
async fn page_has_its_author_space_and_time_of_last_change() -> Result<()> {
    let fixture = setup().await?;
    let mut page = make_confluence_page("1", "One", "100", 2);
    page.version.created_at = page.created_at + time::Duration::days(3);
    let changed = page.version.created_at;
    fixture.mock_api.pages.lock().unwrap().push(page);

    let (_, synced) = sync(&fixture, &HashMap::new(), false).await?;
    let (metadata, attributes) = synced.details(PAGE);
    assert_eq!(metadata.author.as_deref(), Some("Name of user123"));
    assert_eq!(
        metadata.updated_at.unwrap().unix_timestamp(),
        changed.unix_timestamp()
    );
    let space = fixture.mock_api.spaces.lock().unwrap()[0].clone();
    assert_eq!(
        attributes["space"],
        serde_json::json!([space.key, space.name])
    );
    Ok(())
}
