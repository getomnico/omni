use serde::{Deserialize, Deserializer, Serialize};
use shared::db::DocumentAccess;
use shared::models::{AttributeFilter, DateFilter, Document, Facet, UserConfiguration};
use std::collections::HashMap;

#[derive(Debug, Clone, Deserialize, Serialize, Hash, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum SearchMode {
    Fulltext,
    Semantic,
    Hybrid,
}

fn deserialize_user_configuration<'de, D>(deserializer: D) -> Result<UserConfiguration, D::Error>
where
    D: Deserializer<'de>,
{
    Ok(Option::<UserConfiguration>::deserialize(deserializer)?.unwrap_or_default())
}

#[derive(Debug, Clone, Default, Deserialize, Serialize)]
pub struct SearchRequest {
    pub query: String,
    pub source_types: Option<Vec<String>>,
    pub content_types: Option<Vec<String>>,
    /// Attribute filters for filtering by document attributes.
    /// Keys are attribute names, values are AttributeFilter specifications.
    /// Examples:
    /// - `{"status": "Done"}` - exact match
    /// - `{"labels": ["bug", "urgent"]}` - match any of these values
    /// - `{"date": {"gte": "2024-01-01", "lte": "2024-12-31"}}` - date range
    pub attribute_filters: Option<HashMap<String, AttributeFilter>>,
    pub limit: Option<i64>,
    pub offset: Option<i64>,
    pub mode: Option<SearchMode>,
    pub include_facets: Option<bool>,
    pub user_email: Option<String>,
    pub user_id: Option<String>,
    #[serde(default)]
    pub admin_access: bool,
    /// With `admin_access`, the admin who gets the results.
    pub admin_user_id: Option<String>,
    #[serde(default, deserialize_with = "deserialize_user_configuration")]
    pub user_configuration: UserConfiguration,
    pub is_generated_query: Option<bool>,
    pub original_user_query: Option<String>,
    pub document_id: Option<String>,
    // This SearchRequest doubles as a ReadDocumentRequest (because we want to support searching
    // through a single doc, to handle large documents).
    // So these next two fields allow us to read a specific set of lines from the document.
    // Both inclusive.
    pub document_content_start_line: Option<u32>,
    pub document_content_end_line: Option<u32>,
    #[serde(skip)]
    pub date_filter: Option<DateFilter>,
    #[serde(skip)]
    pub person_filters: Option<Vec<String>>,
    #[serde(skip)]
    pub boosted_source_types: Vec<String>,
    #[serde(skip)]
    pub person_boosts: Vec<String>,
}

impl SearchRequest {
    pub fn limit(&self) -> i64 {
        self.limit.unwrap_or(20).clamp(0, 100)
    }

    pub fn offset(&self) -> i64 {
        self.offset.unwrap_or(0).max(0)
    }

    pub fn search_mode(&self) -> &SearchMode {
        self.mode.as_ref().unwrap_or(&SearchMode::Fulltext)
    }

    pub fn include_facets(&self) -> bool {
        self.include_facets.unwrap_or(true)
    }

    pub fn user_email(&self) -> Option<&String> {
        self.user_email.as_ref()
    }

    /// Only valid once the request's identity was checked, because a request without a user
    /// has admin access.
    pub fn document_access(&self) -> DocumentAccess<'_> {
        match &self.user_email {
            Some(email) => DocumentAccess::User(email),
            None => DocumentAccess::Admin {
                user_id: self.admin_user_id.as_deref(),
            },
        }
    }
}

#[derive(Debug, Serialize, Deserialize)]
pub struct SearchResponse {
    pub results: Vec<SearchResult>,
    pub total_count: i64,
    pub query_time_ms: u64,
    pub has_more: bool,
    pub query: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub facets: Option<Vec<Facet>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub active_filters: Option<Vec<Facet>>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SearchResult {
    pub document: Document,
    pub score: f32,
    pub highlights: Vec<String>,
    pub match_type: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub content: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub source_type: Option<String>,
    #[serde(skip_serializing_if = "Vec::is_empty", default)]
    pub also_in: Vec<AlsoIn>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AlsoIn {
    pub source_id: String,
    pub document_id: String,
    pub score: f32,
}

#[derive(Debug, Deserialize)]
pub struct RecentSearchesRequest {
    pub user_id: String,
}

#[derive(Debug, Serialize)]
pub struct RecentSearchesResponse {
    pub searches: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SuggestedQuestion {
    pub question: String,
    pub document_id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SuggestedQuestionsRequest {
    pub user_id: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct SuggestedQuestionsResponse {
    pub questions: Vec<SuggestedQuestion>,
}

#[derive(Debug, Deserialize)]
pub struct TypeaheadQuery {
    pub q: String,
    pub limit: Option<usize>,
    pub user_id: String,
}

impl TypeaheadQuery {
    pub fn limit(&self) -> usize {
        self.limit.unwrap_or(5).min(20)
    }
}

#[derive(Debug, Serialize)]
pub struct TypeaheadResponse {
    pub results: Vec<TypeaheadResult>,
    pub query: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct TypeaheadResult {
    pub document_id: String,
    pub title: String,
    pub url: Option<String>,
    pub source_id: String,
    pub source_type: String,
    pub content_type: String,
}

#[derive(Debug, Serialize)]
pub struct PersonResult {
    pub id: String,
    pub email: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub display_name: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub given_name: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub middle_name: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub surname: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub job_title: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub department: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub division: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub company_name: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub office_location: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub work_country: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub employee_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub employee_type: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cost_center: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub grade: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub band: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub confirmation_status: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub employment_start_date: Option<chrono::NaiveDate>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub employment_end_date: Option<chrono::NaiveDate>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub manager_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub manager_name: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub phone: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub avatar_url: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub top_department: Option<String>,
    pub score: f32,
}

#[derive(Debug, Serialize)]
pub struct PeopleSearchResponse {
    pub people: Vec<PersonResult>,
}

#[derive(Debug, Serialize)]
pub struct AttributeValuesResponse {
    pub attributes: HashMap<String, Vec<String>>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct CapabilityUpsert {
    pub id: String,
    pub capability_type: String,
    pub name: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub publisher_id: Option<String>,
    #[serde(default)]
    pub user_id: Option<String>,
    #[serde(default)]
    pub source_id: Option<String>,
    #[serde(default)]
    pub source_type: Option<String>,
    pub search_text: String,
    pub data: serde_json::Value,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct CapabilitiesUpsertRequest {
    pub capabilities: Vec<CapabilityUpsert>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct CapabilitiesSyncRequest {
    pub publisher_id: String,
    pub capability_type: String,
    pub capabilities: Vec<CapabilityUpsert>,
}

#[derive(Debug, Clone, Serialize)]
pub struct CapabilitiesUpsertResponse {
    pub upserted: usize,
}

#[derive(Debug, Clone, Serialize)]
pub struct CapabilitiesSyncResponse {
    pub upserted: usize,
    pub deleted: u64,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct CapabilitySearchRequest {
    pub capability_type: String,
    pub query: String,
    #[serde(default)]
    pub limit: Option<i64>,
    #[serde(default)]
    pub allowed_ids: Option<Vec<String>>,
    #[serde(default)]
    pub allowed_source_ids: Option<Vec<String>>,
}

impl CapabilitySearchRequest {
    pub fn limit(&self) -> i64 {
        self.limit.unwrap_or(10).clamp(1, 50)
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct CapabilitySearchResult {
    pub id: String,
    pub capability_type: String,
    pub name: String,
    pub description: String,
    pub user_id: Option<String>,
    pub source_id: Option<String>,
    pub source_type: Option<String>,
    pub search_text: String,
    pub data: serde_json::Value,
    pub score: f32,
}

#[derive(Debug, Clone, Serialize)]
pub struct CapabilitySearchResponse {
    pub results: Vec<CapabilitySearchResult>,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_search_request_defaults() {
        let request = SearchRequest {
            query: "test".to_string(),
            ..Default::default()
        };

        assert_eq!(request.limit(), 20);
        assert_eq!(request.offset(), 0);
        assert!(matches!(request.search_mode(), SearchMode::Fulltext));
    }

    #[test]
    fn test_search_request_limits() {
        let request = SearchRequest {
            query: "test".to_string(),
            limit: Some(200),
            offset: Some(-10),
            ..Default::default()
        };

        assert_eq!(request.limit(), 100); // Should be capped at 100
        assert_eq!(request.offset(), 0); // Negative offset should become 0
        let negative = SearchRequest {
            limit: Some(-1),
            ..request
        };
        assert_eq!(negative.limit(), 0);
    }

    #[test]
    fn test_search_modes() {
        let modes = vec![
            SearchMode::Fulltext,
            SearchMode::Semantic,
            SearchMode::Hybrid,
        ];

        for mode in modes {
            let request = SearchRequest {
                query: "test".to_string(),
                mode: Some(mode.clone()),
                ..Default::default()
            };

            match (request.search_mode(), &mode) {
                (SearchMode::Fulltext, SearchMode::Fulltext) => (),
                (SearchMode::Semantic, SearchMode::Semantic) => (),
                (SearchMode::Hybrid, SearchMode::Hybrid) => (),
                _ => panic!("Search mode mismatch"),
            }
        }
    }

    #[test]
    fn test_search_mode_serialization() {
        let mode = SearchMode::Semantic;
        let json = serde_json::to_string(&mode).unwrap();
        assert_eq!(json, "\"semantic\"");

        let mode = SearchMode::Hybrid;
        let json = serde_json::to_string(&mode).unwrap();
        assert_eq!(json, "\"hybrid\"");

        let mode = SearchMode::Fulltext;
        let json = serde_json::to_string(&mode).unwrap();
        assert_eq!(json, "\"fulltext\"");
    }

    #[test]
    fn test_search_mode_deserialization() {
        let mode: SearchMode = serde_json::from_str("\"semantic\"").unwrap();
        assert!(matches!(mode, SearchMode::Semantic));

        let mode: SearchMode = serde_json::from_str("\"hybrid\"").unwrap();
        assert!(matches!(mode, SearchMode::Hybrid));

        let mode: SearchMode = serde_json::from_str("\"fulltext\"").unwrap();
        assert!(matches!(mode, SearchMode::Fulltext));
    }

    #[test]
    fn search_request_accepts_null_user_configuration() {
        let request: SearchRequest = serde_json::from_value(serde_json::json!({
            "query": "status update",
            "user_configuration": null,
        }))
        .unwrap();

        assert_eq!(request.user_configuration, UserConfiguration::default());
    }
}
