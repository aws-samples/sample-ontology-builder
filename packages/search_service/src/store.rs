//! The index's operations on LanceDB, one table per index and project
//! ("{index}__{project}"): put (upsert by key), delete, visible (every key found by a
//! search now) and search (words, meaning and exact values, each its own retrieval under
//! the same filter). A table not written yet has no hits: never an error.

use std::collections::BTreeSet;

use arrow_array::{
    Array, Float32Array, Int64Array, ListArray, RecordBatch, RecordBatchIterator,
    RecordBatchReader, StringArray,
};
use futures::TryStreamExt;
use lancedb::index::Index;
use lancedb::index::scalar::{FtsIndexBuilder, FullTextSearchQuery};
use lancedb::query::{ExecutableQuery, QueryBase, Select};
use lancedb::table::OptimizeAction;
use lancedb::{Connection, DistanceType, Table};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

use crate::filter::{self, Filter};
use crate::schema::{self, IndexSchema, KEY, KEYWORDS, Record, VECTOR};
use crate::tokenize;

pub const MAX_SIZE: usize = 200;

#[derive(Serialize, Debug)]
pub struct Hit {
    pub key: String,
    pub score: f64,
    pub fields: Map<String, Value>,
}

#[derive(Serialize, Default, Debug)]
pub struct Found {
    pub words: Vec<Hit>,
    pub meaning: Vec<Hit>,
    pub exact: Vec<Hit>,
}

#[derive(Deserialize, Debug)]
pub struct Query {
    pub filter: Filter,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub exact: Vec<String>,
    #[serde(default)]
    pub exact_fields: Vec<String>,
    #[serde(default)]
    pub vector: Option<Vec<f32>>,
    #[serde(default = "twenty")]
    pub size: usize,
}

fn twenty() -> usize {
    20
}

fn err(e: impl std::fmt::Display) -> String {
    e.to_string()
}

pub fn table_name(index: &IndexSchema, project: &str) -> Result<String, String> {
    if project.is_empty()
        || !project.chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
    {
        return Err(format!("Not a project id: {project}"));
    }
    Ok(format!("{}__{project}", index.name.replace('-', "_")))
}

async fn existing(db: &Connection, name: &str) -> Result<Option<Table>, String> {
    match db.open_table(name).execute().await {
        Ok(table) => Ok(Some(table)),
        Err(lancedb::Error::TableNotFound { .. }) => Ok(None),
        Err(e) => Err(err(e)),
    }
}

fn project_of_key(key: &str) -> Option<&str> {
    key.split_once('#').map(|(p, _)| p)
}

// A put leaves its rows out of the indexes (a search reads them all the same, flat): the
// table is tidied — small files compacted, new rows indexed, old versions pruned — once
// this many rows wait or this many small files have gathered. Each put tidying took about
// 2 s (2026-11-17: a document's few chunks a put).
const TIDY_ROWS: usize = 2000;
const TIDY_FRAGMENTS: usize = 64;

async fn keywords_index(table: &Table) -> Result<Option<String>, String> {
    Ok(table
        .list_indices()
        .await
        .map_err(err)?
        .into_iter()
        .find(|i| i.columns.iter().any(|c| c == KEYWORDS))
        .map(|i| i.name))
}

async fn keywords_indexed(table: &Table) -> Result<bool, String> {
    Ok(keywords_index(table).await?.is_some())
}

/// The records put, each replacing the one of its key; the keywords index made with the
/// table's first records and brought up to date after each put.
pub async fn put(db: &Connection, index: &str, records: Vec<Record>) -> Result<usize, String> {
    let schema = schema::index(index)?;
    let mut by_project: std::collections::BTreeMap<String, Vec<Record>> = Default::default();
    for record in records {
        let project = match record.fields.get("project_id") {
            Some(Value::String(p)) => p.clone(),
            _ => return Err("A record names its project_id".into()),
        };
        if project_of_key(&record.key) != Some(project.as_str()) {
            return Err(format!("{}: a key starts with its project_id", record.key));
        }
        by_project.entry(project).or_default().push(record);
    }
    let mut written = 0;
    for (project, records) in by_project {
        let name = table_name(schema, &project)?;
        let batch = schema::batch(schema, &records)?;
        let rows = batch.num_rows();
        let table = match existing(db, &name).await? {
            Some(table) => {
                let reader = RecordBatchIterator::new(vec![Ok(batch)], schema.arrow());
                let mut merge = table.merge_insert(&[KEY]);
                merge.when_matched_update_all(None).when_not_matched_insert_all();
                merge.execute(Box::new(reader)).await.map_err(err)?;
                table
            }
            None => {
                let reader: Box<dyn RecordBatchReader + Send> =
                    Box::new(RecordBatchIterator::new(vec![Ok(batch)], schema.arrow()));
                db.create_table(&name, reader).execute().await.map_err(err)?
            }
        };
        if let Some(index) = keywords_index(&table).await? {
            let waiting = table
                .index_stats(&index)
                .await
                .map_err(err)?
                .map(|s| s.num_unindexed_rows)
                .unwrap_or(0);
            let small = table.stats().await.map_err(err)?.fragment_stats.num_small_fragments;
            if waiting >= TIDY_ROWS || small >= TIDY_FRAGMENTS {
                table.optimize(OptimizeAction::All).await.map_err(err)?;
            }
        } else {
            // Words are cut here (tokenize.rs): the index only splits on spaces.
            let fts = FtsIndexBuilder::default()
                .base_tokenizer("whitespace".to_string())
                .lower_case(false)
                .stem(false)
                .remove_stop_words(false)
                .ascii_folding(false)
                .with_position(false);
            table
                .create_index(&[KEYWORDS], Index::FTS(fts))
                .execute()
                .await
                .map_err(err)?;
        }
        written += rows;
    }
    Ok(written)
}

fn quoted(keys: &[String]) -> String {
    keys.iter()
        .map(|k| format!("'{}'", k.replace('\'', "''")))
        .collect::<Vec<_>>()
        .join(", ")
}

/// The keys deleted; a key not there, or of a table never written, is no error.
pub async fn delete(db: &Connection, index: &str, keys: Vec<String>) -> Result<usize, String> {
    let schema = schema::index(index)?;
    let mut by_project: std::collections::BTreeMap<String, Vec<String>> = Default::default();
    for key in keys {
        let project = project_of_key(&key)
            .ok_or_else(|| format!("{key}: a key starts with its project_id"))?
            .to_string();
        by_project.entry(project).or_default().push(key);
    }
    let mut asked = 0;
    for (project, keys) in by_project {
        let Some(table) = existing(db, &table_name(schema, &project)?).await? else {
            continue;
        };
        for chunk in keys.chunks(500) {
            table
                .delete(&format!("`{KEY}` IN ({})", quoted(chunk)))
                .await
                .map_err(err)?;
            asked += chunk.len();
        }
    }
    Ok(asked)
}

fn project(filter: &Filter) -> Result<String, String> {
    filter::project(filter).ok_or_else(|| "A search names its project_id".to_string())
}

/// Whether a search under the filter finds every key now.
pub async fn visible(
    db: &Connection,
    index: &str,
    keys: Vec<String>,
    filter: &Filter,
) -> Result<bool, String> {
    let schema = schema::index(index)?;
    let wanted: BTreeSet<String> = keys.into_iter().collect();
    if wanted.is_empty() {
        return Ok(true);
    }
    let Some(table) = existing(db, &table_name(schema, &project(filter)?)?).await? else {
        return Ok(false);
    };
    let keys: Vec<String> = wanted.iter().cloned().collect();
    let found = table
        .count_rows(Some(format!(
            "({}) AND `{KEY}` IN ({})",
            filter::sql(schema, filter)?,
            quoted(&keys)
        )))
        .await
        .map_err(err)?;
    Ok(found >= wanted.len())
}

fn json_of(array: &dyn Array, row: usize) -> Value {
    if array.is_null(row) {
        return Value::Null;
    }
    if let Some(s) = array.as_any().downcast_ref::<StringArray>() {
        return Value::String(s.value(row).to_string());
    }
    if let Some(i) = array.as_any().downcast_ref::<Int64Array>() {
        return Value::from(i.value(row));
    }
    if let Some(l) = array.as_any().downcast_ref::<ListArray>() {
        let items = l.value(row);
        return Value::Array((0..items.len()).map(|at| json_of(items.as_ref(), at)).collect());
    }
    Value::Null
}

fn hits(batches: &[RecordBatch], score: &str, invert: bool) -> Vec<Hit> {
    let mut out = Vec::new();
    for batch in batches {
        let schema = batch.schema();
        let scores = batch
            .column_by_name(score)
            .and_then(|c| c.as_any().downcast_ref::<Float32Array>().cloned());
        for row in 0..batch.num_rows() {
            let mut fields = Map::new();
            let mut key = String::new();
            for (at, field) in schema.fields().iter().enumerate() {
                let name = field.name();
                if name.starts_with('_') || name == KEYWORDS || name == VECTOR {
                    continue;
                }
                let value = json_of(batch.column(at).as_ref(), row);
                if name == KEY {
                    key = value.as_str().unwrap_or_default().to_string();
                } else if !value.is_null() {
                    fields.insert(name.clone(), value);
                }
            }
            let raw = scores.as_ref().map(|s| s.value(row) as f64).unwrap_or(1.0);
            out.push(Hit { key, score: if invert { 1.0 - raw } else { raw }, fields });
        }
    }
    out
}

async fn collect(query: impl ExecutableQuery) -> Result<Vec<RecordBatch>, String> {
    query.execute().await.map_err(err)?.try_collect().await.map_err(err)
}

/// Words, meaning and exact values, each its own retrieval under the same filter, best
/// first; a retrieval not asked for is empty. A table never written has no hits.
pub async fn search(db: &Connection, index: &str, query: Query) -> Result<Found, String> {
    let schema = schema::index(index)?;
    if !(1..=MAX_SIZE).contains(&query.size) {
        return Err("A search asks for 1 to 200 hits".into());
    }
    let Some(table) = existing(db, &table_name(schema, &project(&query.filter)?)?).await? else {
        return Ok(Found::default());
    };
    let where_ = filter::sql(schema, &query.filter)?;
    let returned = Select::columns(&schema.returned());
    let mut found = Found::default();
    let words = tokenize::words(&query.text);
    if !words.is_empty() && keywords_indexed(&table).await? {
        let fts = FullTextSearchQuery::new(words.join(" "))
            .with_column(KEYWORDS.to_string())
            .map_err(err)?;
        let batches = collect(
            table
                .query()
                .full_text_search(fts)
                .only_if(&where_)
                .select(returned.clone())
                .limit(query.size),
        )
        .await?;
        found.words = hits(&batches, "_score", false);
    }
    if let Some(vector) = &query.vector {
        if vector.len() != schema::DIMENSION as usize {
            return Err("Query vector dimensions differ".into());
        }
        let batches = collect(
            table
                .query()
                .nearest_to(vector.as_slice())
                .map_err(err)?
                .distance_type(DistanceType::Cosine)
                .only_if(&where_)
                .select(returned.clone())
                .limit(query.size),
        )
        .await?;
        found.meaning = hits(&batches, "_distance", true);
    }
    if !query.exact.is_empty() && !query.exact_fields.is_empty() {
        let exact = Filter::Any {
            parts: query
                .exact_fields
                .iter()
                .map(|f| Filter::In {
                    field: f.clone(),
                    values: query.exact.iter().map(|v| Value::String(v.clone())).collect(),
                })
                .collect(),
        };
        let batches = collect(
            table
                .query()
                .only_if(format!("({where_}) AND ({})", filter::sql(schema, &exact)?))
                .select(returned)
                .limit(query.size),
        )
        .await?;
        let mut exact_hits = hits(&batches, "", false);
        exact_hits.sort_by(|a, b| a.key.cmp(&b.key));
        found.exact = exact_hits;
    }
    Ok(found)
}

/// Every record of the project's table given its keywords again from its own text (the
/// tokenizer changed: tokenize.rs), its vector and fields as they are. How many.
pub async fn retokenize(db: &Connection, index: &str, project: &str) -> Result<usize, String> {
    let schema = schema::index(index)?;
    let Some(table) = existing(db, &table_name(schema, project)?).await? else {
        return Ok(0);
    };
    let batches = collect(table.query()).await?;
    let texts: Vec<&str> = schema
        .columns
        .iter()
        .filter(|(_, kind)| *kind == schema::Kind::Text)
        .map(|(name, _)| *name)
        .collect();
    let mut rewritten = Vec::new();
    let mut count = 0;
    for batch in batches {
        let mut keywords = arrow_array::builder::StringBuilder::new();
        for row in 0..batch.num_rows() {
            let mut found = Vec::new();
            for name in &texts {
                if let Some(column) = batch.column_by_name(name) {
                    if let Value::String(text) = json_of(column.as_ref(), row) {
                        found.extend(tokenize::words(&text));
                    }
                }
            }
            keywords.append_value(found.join(" "));
        }
        let at = batch.schema().index_of(KEYWORDS).map_err(err)?;
        let mut columns = batch.columns().to_vec();
        columns[at] = std::sync::Arc::new(keywords.finish());
        count += batch.num_rows();
        rewritten.push(RecordBatch::try_new(batch.schema(), columns).map_err(err)?);
    }
    if rewritten.is_empty() {
        return Ok(0);
    }
    let arrow = rewritten[0].schema();
    let reader = RecordBatchIterator::new(rewritten.into_iter().map(Ok), arrow);
    let mut merge = table.merge_insert(&[KEY]);
    merge.when_matched_update_all(None).when_not_matched_insert_all();
    merge.execute(Box::new(reader)).await.map_err(err)?;
    table.optimize(OptimizeAction::All).await.map_err(err)?;
    Ok(count)
}

