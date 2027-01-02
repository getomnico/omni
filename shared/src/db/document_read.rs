use sqlx::{PgConnection, PgPool, Postgres, Transaction};

use crate::db::error::DatabaseError;

const NO_FILTER: &str = "TRUE";

/// Whose documents a query may return.
#[derive(Debug, Clone, Copy)]
pub enum DocumentAccess<'a> {
    /// Only what the user with this email address can read.
    User(&'a str),
    /// Everything except what other users connected with a login of their own. For admin API
    /// keys. `user_id` is the owner of the key, who still gets their own connections until
    /// they remove them.
    Admin { user_id: Option<&'a str> },
}

/// A transaction for reading documents, limited to what `access` allows.
///
/// For a user, the `begin_document_read` database function works out what they can read. It also
/// switches the transaction to a role for which Postgres hides all other documents. Installs
/// where that role couldn't be created need the condition from [`DocumentRead::filter`], so every
/// query on `documents` must include it.
///
/// Read `documents` only once per query where possible. The planner can't tell how many documents
/// the role can read and assumes there are hardly any, so it picks slow joins for later reads.
/// For the same reason, select documents by id with `id @@@ pdb.term_set($1::text[])`. With
/// `id = ANY($1)`, it goes through every document the user can read.
pub struct DocumentRead {
    tx: Transaction<'static, Postgres>,
    filter: String,
    enforced_by_postgres: bool,
}

impl DocumentRead {
    pub async fn begin(pool: &PgPool, access: DocumentAccess<'_>) -> Result<Self, DatabaseError> {
        let mut tx = pool.begin().await?;
        let (filter, enforced_by_postgres) = match access {
            DocumentAccess::Admin { user_id } => {
                let hidden: Vec<String> = sqlx::query_scalar(
                    "SELECT quote_literal(id) FROM sources
                     WHERE config ? 'user_login'
                       AND (is_deleted OR created_by IS DISTINCT FROM $1)",
                )
                .bind(user_id)
                .fetch_all(&mut *tx)
                .await?;
                let filter = if hidden.is_empty() {
                    NO_FILTER.to_string()
                } else {
                    format!("source_id <> ALL (ARRAY[{}]::text[])", hidden.join(", "))
                };
                (filter, false)
            }
            DocumentAccess::User(email) => {
                let filter: String = sqlx::query_scalar("SELECT begin_document_read($1)")
                    .bind(email)
                    .fetch_one(&mut *tx)
                    .await?;
                let enforced_by_postgres = filter == NO_FILTER;
                (filter, enforced_by_postgres)
            }
        };
        Ok(Self {
            tx,
            filter,
            enforced_by_postgres,
        })
    }

    pub fn filter(&self) -> &str {
        &self.filter
    }

    /// Whether Postgres itself hides the documents that the user can't read.
    pub fn enforced_by_postgres(&self) -> bool {
        self.enforced_by_postgres
    }

    pub fn connection(&mut self) -> &mut PgConnection {
        &mut self.tx
    }

    pub async fn finish(self) -> Result<(), DatabaseError> {
        Ok(self.tx.commit().await?)
    }
}
