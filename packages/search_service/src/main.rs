//! The search service's Lambda entry: one request, one call, its answer as JSON.
//!
//! {"call": "put", "index": ..., "records": [{"key", "fields", "vector"}]}
//! {"call": "delete", "index": ..., "keys": [...]}
//! {"call": "visible", "index": ..., "keys": [...], "filter": {...}}
//! {"call": "search", "index": ..., "query": {"filter", "text", "exact", "exact_fields", "vector", "size"}}
//! {"call": "retokenize", "index": ..., "project": ...}  (keywords cut again from the text)
//!
//! A refused request (unknown index or field, a malformed filter) answers
//! {"error": "...", "refused": true}; a failure of the store raises (the caller retries).

use std::time::Duration;

use knoria_search::filter::Filter;
use knoria_search::schema::Record;
use knoria_search::store;
use lambda_runtime::{Error, LambdaEvent, service_fn};
use lancedb::Connection;
use serde::Deserialize;
use serde_json::{Value, json};
use tokio::sync::OnceCell;

#[derive(Deserialize)]
#[serde(tag = "call", rename_all = "lowercase")]
enum Request {
    Put { index: String, records: Vec<Record> },
    Delete { index: String, keys: Vec<String> },
    Visible { index: String, keys: Vec<String>, filter: Filter },
    Search { index: String, query: store::Query },
    Retokenize { index: String, project: String },
}

static DB: OnceCell<Connection> = OnceCell::const_new();

async fn db() -> Result<&'static Connection, Error> {
    DB.get_or_try_init(|| async {
        let uri = std::env::var("KNORIA_SEARCH_URI")?;
        // Every read sees the latest commit: a write is found by the next search.
        Ok::<_, Error>(
            lancedb::connect(&uri)
                .read_consistency_interval(Duration::ZERO)
                .execute()
                .await?,
        )
    })
    .await
}

fn is_refusal(message: &str) -> bool {
    ["No search index", "no field", "not a value", "not an integer", "Not a project id",
     "names its project_id", "starts with its project_id", "Invalid search record",
     "dimensions differ", "1 to 200", "a list, not"]
        .iter()
        .any(|m| message.contains(m))
}

async fn handle(event: LambdaEvent<Value>) -> Result<Value, Error> {
    let request: Request = match serde_json::from_value(event.payload) {
        Ok(r) => r,
        Err(e) => return Ok(json!({"error": e.to_string(), "refused": true})),
    };
    let db = db().await?;
    let done = match request {
        Request::Put { index, records } => store::put(db, &index, records).await.map(|n| json!({"written": n})),
        Request::Delete { index, keys } => store::delete(db, &index, keys).await.map(|n| json!({"deleted": n})),
        Request::Visible { index, keys, filter } => {
            store::visible(db, &index, keys, &filter).await.map(|v| json!({"visible": v}))
        }
        Request::Retokenize { index, project } => store::retokenize(db, &index, &project)
            .await
            .map(|n| json!({"retokenized": n})),
        Request::Search { index, query } => store::search(db, &index, query)
            .await
            .map(|f| serde_json::to_value(f).unwrap_or_default()),
    };
    match done {
        Ok(v) => Ok(v),
        Err(message) if is_refusal(&message) => Ok(json!({"error": message, "refused": true})),
        Err(message) => Err(message.into()),
    }
}

#[tokio::main]
async fn main() -> Result<(), Error> {
    tracing_subscriber::fmt().json().without_time().with_env_filter(
        tracing_subscriber::EnvFilter::from_default_env(),
    ).init();
    lambda_runtime::run(service_fn(handle)).await
}
