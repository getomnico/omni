use omni_atlassian_connector::AtlassianCredentials;
use omni_atlassian_connector::models::{
    ConfluenceContent, ConfluencePage, ConfluencePageBody, ConfluencePageLinks,
    ConfluencePageStatus, ConfluenceSpace, ConfluenceVersion, JiraFields, JiraIssue, JiraIssueType,
    JiraProject, JiraStatus, JiraStatusCategory,
};
use std::collections::HashMap;
use time::OffsetDateTime;

use super::{TEST_CLOUD_ID, TEST_DOMAIN, TEST_SA_TOKEN};

pub const SOURCE_ID: &str = "01JGF7V3E0Y2R1X8P5Q7W9T4N7";

pub fn test_credentials() -> AtlassianCredentials {
    AtlassianCredentials::new(
        TEST_DOMAIN.to_string(),
        TEST_CLOUD_ID.to_string(),
        TEST_SA_TOKEN.to_string(),
    )
}

pub fn make_confluence_space(id: &str, key: &str, name: &str) -> ConfluenceSpace {
    ConfluenceSpace {
        id: id.to_string(),
        key: key.to_string(),
        name: name.to_string(),
        r#type: "global".to_string(),
    }
}

pub fn make_confluence_page(id: &str, title: &str, space_id: &str, version: i32) -> ConfluencePage {
    ConfluencePage {
        id: id.to_string(),
        status: ConfluencePageStatus::Current,
        title: title.to_string(),
        space_id: space_id.to_string(),
        parent_id: None,
        parent_type: None,
        position: None,
        author_id: "user123".to_string(),
        owner_id: None,
        last_owner_id: None,
        subtype: None,
        created_at: OffsetDateTime::now_utc(),
        version: ConfluenceVersion {
            created_at: OffsetDateTime::now_utc(),
            message: String::new(),
            number: version,
            minor_edit: false,
            author_id: "user123".to_string(),
        },
        body: Some(ConfluencePageBody {
            storage: Some(ConfluenceContent {
                value: format!("<p>Content of {}</p>", title),
                representation: "storage".to_string(),
            }),
            atlas_doc_format: None,
        }),
        links: ConfluencePageLinks {
            webui: format!("/spaces/TEST/pages/{}/{}", id, title.replace(' ', "+")),
            editui: String::new(),
            tinyui: String::new(),
        },
    }
}

pub fn make_jira_issue(key: &str, summary: &str, project_key: &str) -> JiraIssue {
    JiraIssue {
        id: "10001".to_string(),
        key: key.to_string(),
        self_url: format!("https://{}/rest/api/3/issue/10001", TEST_DOMAIN),
        fields: JiraFields {
            summary: summary.to_string(),
            description: None,
            issuetype: JiraIssueType {
                id: "1".to_string(),
                name: "Bug".to_string(),
                icon_url: None,
            },
            status: JiraStatus {
                id: "1".to_string(),
                name: "Open".to_string(),
                status_category: JiraStatusCategory {
                    id: 1,
                    name: "New".to_string(),
                    key: "new".to_string(),
                    color_name: "blue-gray".to_string(),
                },
            },
            priority: None,
            assignee: None,
            reporter: None,
            creator: None,
            project: JiraProject {
                id: "10000".to_string(),
                key: project_key.to_string(),
                name: "Test Project".to_string(),
                avatar_urls: None,
            },
            created: "2024-01-01T10:00:00.000+0000".to_string(),
            updated: "2024-01-01T10:00:00.000+0000".to_string(),
            labels: None,
            comment: None,
            components: None,
            security: Some(None),
            issuerestriction: None,
            extra_fields: HashMap::new(),
        },
    }
}
