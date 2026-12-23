//! Search over a user's own past chats, by title and message content.
//!
//! Chats are private: every query here is filtered by the user.

use serde::{Deserialize, Serialize};
use sqlx::{FromRow, PgPool, Postgres, QueryBuilder};
use time::OffsetDateTime;

const DEFAULT_LIMIT: i64 = 20;
const MAX_LIMIT: i64 = 50;
/// A search gets slower with every word.
const MAX_TITLE_WORDS: usize = 16;
/// How many matches from each index are ranked, per result asked for. Without a cap, a
/// common word typed into the search box would sort the user's whole history.
const CANDIDATES_PER_RESULT: i64 = 10;
/// Reciprocal rank fusion: the usual constant, which keeps one list from swamping the other.
const RANK_FUSION_K: i64 = 60;

const HIGHLIGHT_START: char = '\u{2}';
const HIGHLIGHT_STOP: char = '\u{3}';

/// Messages don't touch chats.updated_at, so a chat's last activity is its newest message.
const LAST_ACTIVITY_SQL: &str = "GREATEST(c.updated_at, \
     (SELECT MAX(lm.created_at) FROM chat_messages lm WHERE lm.chat_id = c.id))";

#[derive(Debug, Deserialize)]
pub struct ChatSearchRequest {
    pub user_id: String,
    pub query: String,
    pub limit: Option<i64>,
    pub exclude_chat_id: Option<String>,
    /// Required, so that a caller cannot reach every project by leaving it out.
    pub scope: ChatScope,
    /// Inclusive bound on the chat's last activity.
    #[serde(default, with = "time::serde::rfc3339::option")]
    pub since: Option<OffsetDateTime>,
    /// Exclusive bound on the chat's last activity.
    #[serde(default, with = "time::serde::rfc3339::option")]
    pub until: Option<OffsetDateTime>,
}

/// Which projects' chats a search covers.
#[derive(Debug, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum ChatScope {
    AllProjects,
    /// Only the chats of one project.
    Project {
        project_id: String,
    },
    /// Chats in no project, plus those of the current chat's project, if any.
    OutsideOtherProjects {
        current_project_id: Option<String>,
    },
}

#[derive(Debug, Serialize)]
pub struct ChatSearchResponse {
    pub results: Vec<ChatSearchResult>,
}

#[derive(Debug, Serialize)]
pub struct ChatSearchResult {
    pub chat_id: String,
    pub title: Option<String>,
    pub title_parts: Vec<HighlightPart>,
    #[serde(with = "time::serde::rfc3339")]
    pub last_activity_at: OffsetDateTime,
    pub message_count: i64,
    pub source: MatchSource,
    pub snippet: Option<ChatSnippet>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum MatchSource {
    Title,
    Message,
}

/// The message shown for a result: the matching one, or for a title match the chat's first.
#[derive(Debug, Serialize)]
pub struct ChatSnippet {
    pub message_id: String,
    /// The start of the message.
    pub text: String,
    /// An excerpt around the matching words.
    pub parts: Vec<HighlightPart>,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct HighlightPart {
    pub text: String,
    #[serde(rename = "match")]
    pub is_match: bool,
}

#[derive(FromRow)]
struct ChatSearchRow {
    id: String,
    title: Option<String>,
    title_headline: Option<String>,
    last_activity_at: OffsetDateTime,
    message_count: i64,
    matched: bool,
    message_id: Option<String>,
    snippet_text: Option<String>,
    snippet_headline: Option<String>,
}

pub struct ChatSearchRepository<'a> {
    pool: &'a PgPool,
}

impl<'a> ChatSearchRepository<'a> {
    pub fn new(pool: &'a PgPool) -> Self {
        Self { pool }
    }

    /// A title matches on whole words of the query, a message on any of them. The two are
    /// scored by different indexes, so their scores cannot be compared and the results are
    /// merged by their position in each list.
    pub async fn search(
        &self,
        request: &ChatSearchRequest,
    ) -> Result<Vec<ChatSearchResult>, sqlx::Error> {
        let title_words = self.title_words(&request.query).await?;
        let limit = request.limit.unwrap_or(DEFAULT_LIMIT).clamp(1, MAX_LIMIT);
        let candidates = limit * CANDIDATES_PER_RESULT;

        // Conditions that don't apply are left out rather than switched off by a
        // parameter: ParadeDB cannot run such a query once Postgres picks a generic
        // plan for it.
        let mut query = QueryBuilder::new("WITH title_matches AS (");
        query.push("SELECT c.id, pdb.score(c.id) AS score FROM chats c WHERE (");
        if title_words.is_empty() {
            query.push("FALSE");
        }
        for (index, word) in title_words.into_iter().enumerate() {
            if index > 0 {
                query.push(" OR ");
            }
            query.push("c.title &&& ").push_bind(word).push("::text");
        }
        query.push(")");
        push_visible(&mut query, request);

        query.push(" ORDER BY score DESC, c.id LIMIT ");
        query.push_bind(candidates);

        query.push(
            "), message_candidates AS (
                SELECT c.id, cm.id AS message_id, pdb.score(cm.id) AS score
                FROM chat_messages cm
                JOIN chats c ON c.id = cm.chat_id
                WHERE cm.content_text ||| ",
        );
        query.push_bind(request.query.clone()).push("::text");
        push_visible(&mut query, request);

        query.push(" ORDER BY score DESC, cm.id LIMIT ");
        query.push_bind(candidates);

        query.push(
            "), message_matches AS (
                SELECT DISTINCT ON (id) id, message_id, score
                FROM message_candidates
                ORDER BY id, score DESC, message_id
            ),
            positions AS (
                SELECT id, ROW_NUMBER() OVER (ORDER BY score DESC, id) AS position
                FROM title_matches
                UNION ALL
                SELECT id, ROW_NUMBER() OVER (ORDER BY score DESC, id) AS position
                FROM message_matches
            ),
            ranked AS (
                SELECT id, SUM(1.0 / (position + ",
        );
        query.push(RANK_FUSION_K).push(format!(
            ")) AS rank FROM positions GROUP BY id
            ),
            top AS (
                SELECT c.id, c.title, ranked.rank, {LAST_ACTIVITY_SQL} AS last_activity_at
                FROM ranked
                JOIN chats c ON c.id = ranked.id
                ORDER BY ranked.rank DESC, last_activity_at DESC, c.id
                LIMIT "
        ));
        query.push_bind(request.limit.unwrap_or(DEFAULT_LIMIT).clamp(1, MAX_LIMIT));

        query.push(
            ")
            SELECT
                top.id,
                top.title,
                ts_headline('simple', top.title, plainto_tsquery('simple', ",
        );
        query.push_bind(request.query.clone());
        query.push("), ").push_bind(format!(
            "StartSel={HIGHLIGHT_START}, StopSel={HIGHLIGHT_STOP}, HighlightAll=true"
        ));
        query.push(
            ") AS title_headline,
                top.last_activity_at,
                (SELECT COUNT(*) FROM chat_messages n WHERE n.chat_id = top.id) AS message_count,
                message.id IS NOT NULL AS matched,
                COALESCE(message.message_id, preview.id) AS message_id,
                left(COALESCE(matched.content_text, preview.content_text), 500) AS snippet_text,
                CASE
                    WHEN message.id IS NOT NULL
                        THEN ts_headline('simple', matched.content_text, plainto_tsquery('simple', ",
        );
        query.push_bind(request.query.clone());
        query.push("), ").push_bind(format!(
            "StartSel={HIGHLIGHT_START}, StopSel={HIGHLIGHT_STOP}, \
             MaxFragments=2, MaxWords=24, MinWords=6"
        ));
        query.push(
            ")
                    ELSE left(regexp_replace(preview.content_text, '[[:space:]]+', ' ', 'g'), 180)
                END AS snippet_headline
            FROM top
            LEFT JOIN message_matches message ON message.id = top.id
            LEFT JOIN chat_messages matched ON matched.id = message.message_id
            LEFT JOIN LATERAL (
                SELECT cm.id, cm.content_text
                FROM chat_messages cm
                WHERE message.id IS NULL
                  AND cm.chat_id = top.id
                  AND cm.content_text IS NOT NULL
                  AND btrim(cm.content_text) <> ''
                ORDER BY cm.message_seq_num ASC
                LIMIT 1
            ) preview ON TRUE
            ORDER BY top.rank DESC, top.last_activity_at DESC, top.id",
        );

        let rows: Vec<ChatSearchRow> = query.build_query_as().fetch_all(self.pool).await?;
        Ok(rows.into_iter().map(ChatSearchResult::from).collect())
    }

    /// Titles are indexed as n-grams, which ParadeDB cannot filter stopwords from, so
    /// they are dropped from the query here. Titles match inside words: "the" would
    /// otherwise match "Weather".
    async fn title_words(&self, query: &str) -> Result<Vec<String>, sqlx::Error> {
        let words: Vec<String> =
            sqlx::query_scalar("SELECT $1::text::pdb.simple('stopwords_language=english')::text[]")
                .bind(query)
                .fetch_one(self.pool)
                .await?;

        let mut unique: Vec<String> = Vec::new();
        for word in words {
            if unique.len() < MAX_TITLE_WORDS && !unique.contains(&word) {
                unique.push(word);
            }
        }
        Ok(unique)
    }
}

/// The chats a request may see, as conditions on `c`.
fn push_visible(query: &mut QueryBuilder<'_, Postgres>, request: &ChatSearchRequest) {
    // Without the cast the column would be compared as text.
    query
        .push(" AND c.user_id = ")
        .push_bind(request.user_id.clone())
        .push("::bpchar AND c.is_deleted = FALSE");
    if let Some(chat_id) = &request.exclude_chat_id {
        query
            .push(" AND c.id <> ")
            .push_bind(chat_id.clone())
            .push("::varchar");
    }
    match &request.scope {
        ChatScope::AllProjects => {}
        ChatScope::Project { project_id } => {
            query
                .push(" AND c.project_id = ")
                .push_bind(project_id.clone())
                .push("::bpchar");
        }
        ChatScope::OutsideOtherProjects { current_project_id } => {
            query.push(" AND (c.project_id IS NULL");
            if let Some(project_id) = current_project_id {
                query
                    .push(" OR c.project_id = ")
                    .push_bind(project_id.clone())
                    .push("::bpchar");
            }
            query.push(")");
        }
    }
    if let Some(since) = request.since {
        query
            .push(format!(" AND {LAST_ACTIVITY_SQL} >= "))
            .push_bind(since);
    }
    if let Some(until) = request.until {
        query
            .push(format!(" AND {LAST_ACTIVITY_SQL} < "))
            .push_bind(until);
    }
}

impl From<ChatSearchRow> for ChatSearchResult {
    fn from(row: ChatSearchRow) -> Self {
        let parts = |headline: Option<String>| {
            headline
                .map(|text| highlight_parts(&text))
                .unwrap_or_default()
        };
        let snippet = match (row.message_id, row.snippet_text) {
            (Some(message_id), Some(text)) => Some(ChatSnippet {
                message_id,
                text,
                parts: parts(row.snippet_headline),
            }),
            _ => None,
        };
        Self {
            chat_id: row.id,
            title: row.title,
            title_parts: parts(row.title_headline),
            last_activity_at: row.last_activity_at,
            message_count: row.message_count,
            source: if row.matched {
                MatchSource::Message
            } else {
                MatchSource::Title
            },
            snippet,
        }
    }
}

/// Split a `ts_headline` result at its markers into plain and matching parts.
fn highlight_parts(headline: &str) -> Vec<HighlightPart> {
    let mut parts = Vec::new();
    let mut push = |text: &str, is_match: bool| {
        if !text.is_empty() {
            parts.push(HighlightPart {
                text: text.to_string(),
                is_match,
            });
        }
    };

    let mut rest = headline;
    while let Some((before, after)) = rest.split_once(HIGHLIGHT_START) {
        push(before, false);
        match after.split_once(HIGHLIGHT_STOP) {
            Some((matched, remainder)) => {
                push(matched, true);
                rest = remainder;
            }
            None => rest = after,
        }
    }
    push(rest, false);
    parts
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn highlight_parts_splits_at_the_markers() {
        let parts = highlight_parts("alpha \u{2}bravo\u{3} <b>charlie</b>");
        let found: Vec<(&str, bool)> = parts
            .iter()
            .map(|part| (part.text.as_str(), part.is_match))
            .collect();
        assert_eq!(
            found,
            [
                ("alpha ", false),
                ("bravo", true),
                (" <b>charlie</b>", false)
            ]
        );
    }
}
