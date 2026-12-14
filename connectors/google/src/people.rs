//! Maps Google Workspace directory users to person events.

use std::collections::{BTreeMap, HashMap};

use anyhow::Result;
use omni_connector_sdk::{DirectoryTier, PersonSyncRecord};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::admin::UserName;

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DirectoryUser {
    pub id: String,
    pub primary_email: String,
    pub name: Option<UserName>,
    #[serde(default)]
    pub suspended: bool,
    #[serde(default)]
    pub archived: bool,
    #[serde(default)]
    pub organizations: Vec<Organization>,
    #[serde(default)]
    pub relations: Vec<Relation>,
    #[serde(default)]
    pub external_ids: Vec<ExternalId>,
    #[serde(default)]
    pub locations: Vec<Location>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Organization {
    #[serde(default)]
    pub primary: bool,
    pub title: Option<String>,
    pub department: Option<String>,
    pub cost_center: Option<String>,
    pub location: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Relation {
    #[serde(rename = "type")]
    pub kind: Option<String>,
    pub value: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ExternalId {
    #[serde(rename = "type")]
    pub kind: Option<String>,
    pub value: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Location {
    #[serde(rename = "type")]
    pub kind: Option<String>,
    pub area: Option<String>,
    pub building_id: Option<String>,
}

/// What the last run reported for each directory user, keyed by lowercased
/// email, so that later runs only send changes.
pub type DirectoryPeopleState = BTreeMap<String, DirectoryPersonState>;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "status", rename_all = "snake_case")]
pub enum DirectoryPersonState {
    Active { fingerprint: String },
    Inactive,
}

#[derive(Debug)]
pub enum PersonChange {
    Sync(Box<PersonSyncRecord>),
    Delete(String),
}

/// Compare the full directory listing with the previous run. Returns the events
/// to send and the state to persist once they are sent.
pub fn plan_people_changes(
    users: &[DirectoryUser],
    previous: Option<&DirectoryPeopleState>,
) -> Result<(Vec<PersonChange>, DirectoryPeopleState)> {
    let ids_by_email: HashMap<String, &str> = users
        .iter()
        .filter(|user| is_active(user))
        .map(|user| (user.primary_email.to_lowercase(), user.id.as_str()))
        .collect();

    let mut updates = Vec::new();
    let mut current = DirectoryPeopleState::new();
    for user in users {
        let email = user.primary_email.to_lowercase();
        let (state, change) = if is_active(user) {
            let record = person_record(user, &ids_by_email);
            let fingerprint = format!("{:x}", Sha256::digest(serde_json::to_vec(&record)?));
            (
                DirectoryPersonState::Active { fingerprint },
                PersonChange::Sync(Box::new(record)),
            )
        } else {
            (
                DirectoryPersonState::Inactive,
                PersonChange::Delete(email.clone()),
            )
        };
        if previous.and_then(|people| people.get(&email)) != Some(&state) {
            updates.push(change);
        }
        current.insert(email, state);
    }

    // Deleted users, and old addresses of renamed ones, drop out of the listing.
    let mut changes: Vec<PersonChange> = previous
        .into_iter()
        .flatten()
        .filter(|(email, state)| {
            **state != DirectoryPersonState::Inactive && !current.contains_key(*email)
        })
        .map(|(email, _)| PersonChange::Delete(email.clone()))
        .collect();
    changes.extend(updates);

    Ok((changes, current))
}

fn is_active(user: &DirectoryUser) -> bool {
    !user.suspended && !user.archived
}

fn person_record(user: &DirectoryUser, ids_by_email: &HashMap<String, &str>) -> PersonSyncRecord {
    // Directories filled through the API often leave `primary` unset.
    let organization =
        user.organizations
            .iter()
            .find(|org| org.primary)
            .or(match user.organizations.as_slice() {
                [only] => Some(only),
                _ => None,
            });
    let manager_external_id = user
        .relations
        .iter()
        .filter(|relation| relation.kind.as_deref() == Some("manager"))
        .find_map(|relation| non_blank(relation.value.as_deref()))
        .and_then(|email| ids_by_email.get(&email.to_lowercase()))
        .filter(|id| **id != user.id)
        .map(|id| id.to_string());
    let employee_id = user
        .external_ids
        .iter()
        .filter(|external_id| external_id.kind.as_deref() == Some("organization"))
        .find_map(|external_id| non_blank(external_id.value.as_deref()));
    let name = user.name.as_ref();

    PersonSyncRecord {
        external_id: user.id.clone(),
        email: user.primary_email.to_lowercase(),
        display_name: name.and_then(|n| non_blank(n.full_name.as_deref())),
        given_name: name.and_then(|n| non_blank(n.given_name.as_deref())),
        middle_name: None,
        surname: name.and_then(|n| non_blank(n.family_name.as_deref())),
        job_title: organization.and_then(|org| non_blank(org.title.as_deref())),
        department: organization.and_then(|org| non_blank(org.department.as_deref())),
        division: None,
        company_name: None,
        office_location: organization
            .and_then(|org| non_blank(org.location.as_deref()))
            .or_else(|| office_from_locations(&user.locations)),
        work_country: None,
        employee_id,
        employee_type: None,
        cost_center: organization.and_then(|org| non_blank(org.cost_center.as_deref())),
        grade: None,
        band: None,
        confirmation_status: None,
        employment_start_date: None,
        employment_end_date: None,
        phone: None,
        is_active: None,
        top_department: None,
        manager_external_id,
        source_updated_at: None,
        directory_tier: Some(DirectoryTier::IdentityProvider),
    }
}

/// The `default` location is the user's usual one; any other entry is a fallback.
fn office_from_locations(locations: &[Location]) -> Option<String> {
    let is_default = |location: &&Location| location.kind.as_deref() == Some("default");
    locations
        .iter()
        .filter(is_default)
        .chain(locations.iter().filter(|location| !is_default(location)))
        .find_map(|location| {
            non_blank(location.area.as_deref())
                .or_else(|| non_blank(location.building_id.as_deref()))
        })
}

fn non_blank(value: Option<&str>) -> Option<String> {
    value
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(str::to_string)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{Value, json};

    fn user(value: Value) -> DirectoryUser {
        serde_json::from_value(value).unwrap()
    }

    fn basic_user(id: &str, email: &str) -> DirectoryUser {
        user(json!({"id": id, "primaryEmail": email}))
    }

    fn synced<'a>(changes: &'a [PersonChange], email: &str) -> &'a PersonSyncRecord {
        changes
            .iter()
            .find_map(|change| match change {
                PersonChange::Sync(record) if record.email == email => Some(record.as_ref()),
                _ => None,
            })
            .unwrap_or_else(|| panic!("no person sync for {email}"))
    }

    fn deleted(changes: &[PersonChange]) -> Vec<&str> {
        changes
            .iter()
            .filter_map(|change| match change {
                PersonChange::Delete(email) => Some(email.as_str()),
                _ => None,
            })
            .collect()
    }

    #[test]
    fn maps_directory_fields_and_resolves_manager() {
        let users = [
            user(json!({
                "id": "100",
                "primaryEmail": "Ada@Example.com",
                "name": {"fullName": "Ada Lovelace", "givenName": "Ada", "familyName": "Lovelace"},
                "organizations": [
                    {"title": "Advisor", "department": "Board"},
                    {"primary": true, "title": "Engineer", "department": "Platform", "costCenter": "CC-7"}
                ],
                "relations": [
                    {"type": "assistant", "value": "someone@example.com"},
                    {"type": "manager", "value": "Grace@Example.com"}
                ],
                "externalIds": [
                    {"type": "account", "value": "acct-1"},
                    {"type": "organization", "value": "E-42"}
                ],
                "locations": [
                    {"type": "desk", "area": "Desk 4"},
                    {"type": "default", "area": "London"}
                ]
            })),
            basic_user("200", "grace@example.com"),
        ];

        let (changes, _) = plan_people_changes(&users, None).unwrap();

        let ada = synced(&changes, "ada@example.com");
        assert_eq!(ada.external_id, "100");
        assert_eq!(ada.display_name.as_deref(), Some("Ada Lovelace"));
        assert_eq!(ada.given_name.as_deref(), Some("Ada"));
        assert_eq!(ada.surname.as_deref(), Some("Lovelace"));
        assert_eq!(ada.job_title.as_deref(), Some("Engineer"));
        assert_eq!(ada.department.as_deref(), Some("Platform"));
        assert_eq!(ada.cost_center.as_deref(), Some("CC-7"));
        assert_eq!(ada.employee_id.as_deref(), Some("E-42"));
        assert_eq!(ada.office_location.as_deref(), Some("London"));
        assert_eq!(ada.manager_external_id.as_deref(), Some("200"));
        let grace = synced(&changes, "grace@example.com");
        assert_eq!(grace.department, None);
        assert_eq!(grace.manager_external_id, None);
    }

    #[test]
    fn leaves_manager_empty_when_not_an_active_directory_user() {
        let users = [
            user(json!({
                "id": "1",
                "primaryEmail": "a@example.com",
                "relations": [{"type": "manager", "value": "ceo@elsewhere.com"}]
            })),
            user(json!({
                "id": "2",
                "primaryEmail": "b@example.com",
                "relations": [{"type": "manager", "value": "gone@example.com"}]
            })),
            user(json!({"id": "3", "primaryEmail": "gone@example.com", "suspended": true})),
            user(json!({
                "id": "4",
                "primaryEmail": "self@example.com",
                "relations": [{"type": "manager", "value": "self@example.com"}]
            })),
        ];

        let (changes, _) = plan_people_changes(&users, None).unwrap();

        for email in ["a@example.com", "b@example.com", "self@example.com"] {
            assert_eq!(synced(&changes, email).manager_external_id, None);
        }
    }

    #[test]
    fn suspended_and_archived_users_are_deleted() {
        let users = [
            user(json!({"id": "1", "primaryEmail": "s@example.com", "suspended": true})),
            user(json!({"id": "2", "primaryEmail": "z@example.com", "archived": true})),
        ];

        let (changes, state) = plan_people_changes(&users, None).unwrap();
        assert_eq!(deleted(&changes), ["s@example.com", "z@example.com"]);
        assert_eq!(changes.len(), 2);

        let (changes, _) = plan_people_changes(&users, Some(&state)).unwrap();
        assert!(changes.is_empty());
    }

    #[test]
    fn later_runs_only_send_changes() {
        let first = [
            basic_user("1", "stays@example.com"),
            basic_user("2", "removed@example.com"),
            basic_user("3", "suspended@example.com"),
            basic_user("4", "promoted@example.com"),
        ];
        let (changes, state) = plan_people_changes(&first, None).unwrap();
        assert_eq!(changes.len(), 4);

        let second = [
            basic_user("1", "stays@example.com"),
            user(json!({"id": "3", "primaryEmail": "suspended@example.com", "suspended": true})),
            user(json!({
                "id": "4",
                "primaryEmail": "promoted@example.com",
                "organizations": [{"title": "Director"}]
            })),
        ];
        let (changes, state) = plan_people_changes(&second, Some(&state)).unwrap();
        assert_eq!(changes.len(), 3);
        assert_eq!(
            deleted(&changes),
            ["removed@example.com", "suspended@example.com"]
        );
        assert_eq!(
            synced(&changes, "promoted@example.com")
                .job_title
                .as_deref(),
            Some("Director")
        );

        let (changes, _) = plan_people_changes(&second, Some(&state)).unwrap();
        assert!(changes.is_empty());
    }
}
