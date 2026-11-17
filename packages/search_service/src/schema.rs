//! Each index's columns, as the Python adapter writes them (application/search/
//! search_index.py: DOCUMENTS, KNOWLEDGE). A record's fields are these columns; any other
//! field is refused, so a record never carries what the filter language cannot say.

use std::collections::HashMap;
use std::sync::Arc;

use arrow_array::builder::{
    FixedSizeListBuilder, Float32Builder, Int64Builder, ListBuilder, StringBuilder,
};
use arrow_array::{ArrayRef, RecordBatch};
use arrow_schema::{DataType, Field, Schema};
use serde::Deserialize;
use serde_json::Value;

use crate::tokenize;

pub const DIMENSION: i32 = 1024;
pub const KEY: &str = "key";
pub const KEYWORDS: &str = "keywords";
pub const VECTOR: &str = "vector";

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Kind {
    Str,
    Int,
    StrList,
    /// A text field: kept as written, and its words are the record's keywords.
    Text,
}

pub struct IndexSchema {
    pub name: &'static str,
    pub columns: &'static [(&'static str, Kind)],
}

pub const DOCUMENTS: IndexSchema = IndexSchema {
    name: "documents-v1",
    columns: &[
        ("project_id", Kind::Str),
        ("document_id", Kind::Str),
        ("document_version", Kind::Str),
        ("analysis_version", Kind::Int),
        ("collection_id", Kind::Str),
        ("segment", Kind::Int),
        ("start", Kind::Int),
        ("end", Kind::Int),
        ("source_sha256", Kind::Str),
        ("text", Kind::Text),
        ("context", Kind::Text),
    ],
};

pub const KNOWLEDGE: IndexSchema = IndexSchema {
    name: "knowledge-v1",
    columns: &[
        ("project_id", Kind::Str),
        ("kind", Kind::Str),
        ("item_id", Kind::Str),
        ("text_sha", Kind::Str),
        ("meaning_id", Kind::Str),
        ("required_tables", Kind::StrList),
        ("required_columns", Kind::StrList),
        ("services", Kind::StrList),
        ("aliases", Kind::StrList),
        ("labels", Kind::Text),
        ("text", Kind::Text),
    ],
};

pub fn index(name: &str) -> Result<&'static IndexSchema, String> {
    match name {
        "documents-v1" => Ok(&DOCUMENTS),
        "knowledge-v1" => Ok(&KNOWLEDGE),
        other => Err(format!("No search index {other}")),
    }
}

impl IndexSchema {
    pub fn kind(&self, column: &str) -> Option<Kind> {
        self.columns.iter().find(|(name, _)| *name == column).map(|(_, kind)| *kind)
    }

    pub fn arrow(&self) -> Arc<Schema> {
        let mut fields = vec![Field::new(KEY, DataType::Utf8, false)];
        for (name, kind) in self.columns {
            fields.push(match kind {
                Kind::Str | Kind::Text => Field::new(*name, DataType::Utf8, true),
                Kind::Int => Field::new(*name, DataType::Int64, true),
                Kind::StrList => Field::new(
                    *name,
                    DataType::List(Arc::new(Field::new("item", DataType::Utf8, true))),
                    true,
                ),
            });
        }
        fields.push(Field::new(KEYWORDS, DataType::Utf8, true));
        fields.push(Field::new(
            VECTOR,
            DataType::FixedSizeList(Arc::new(Field::new("item", DataType::Float32, true)), DIMENSION),
            true,
        ));
        Arc::new(Schema::new(fields))
    }

    /// The columns a hit returns: every field, never the keywords or the vector.
    pub fn returned(&self) -> Vec<String> {
        std::iter::once(KEY.to_string())
            .chain(self.columns.iter().map(|(name, _)| name.to_string()))
            .collect()
    }
}

#[derive(Deserialize)]
pub struct Record {
    pub key: String,
    pub fields: HashMap<String, Value>,
    #[serde(default)]
    pub vector: Option<Vec<f32>>,
}

pub fn check(schema: &IndexSchema, record: &Record) -> Result<(), String> {
    if record.key.is_empty() || record.key.len() > 512 {
        return Err("Invalid search record key".into());
    }
    for name in record.fields.keys() {
        if schema.kind(name).is_none() {
            return Err(format!("{}: no field {name}", schema.name));
        }
    }
    if let Some(vector) = &record.vector {
        if vector.len() != DIMENSION as usize || !vector.iter().all(|v| v.is_finite()) {
            return Err("Invalid search record vector".into());
        }
    }
    Ok(())
}

fn text_of(value: Option<&Value>) -> Option<String> {
    match value {
        None | Some(Value::Null) => None,
        Some(Value::String(s)) => Some(s.clone()),
        Some(other) => Some(other.to_string()),
    }
}

/// The records as one batch of the index's columns, their keywords cut from their text.
pub fn batch(schema: &IndexSchema, records: &[Record]) -> Result<RecordBatch, String> {
    let mut columns: Vec<ArrayRef> = Vec::new();
    let mut keys = StringBuilder::new();
    for record in records {
        check(schema, record)?;
        keys.append_value(&record.key);
    }
    columns.push(Arc::new(keys.finish()));
    let mut words: Vec<Vec<String>> = vec![Vec::new(); records.len()];
    for (name, kind) in schema.columns {
        let values = records.iter().map(|r| r.fields.get(*name));
        match kind {
            Kind::Str | Kind::Text => {
                let mut b = StringBuilder::new();
                for (at, value) in values.enumerate() {
                    let text = text_of(value);
                    if *kind == Kind::Text {
                        if let Some(t) = &text {
                            words[at].extend(tokenize::words(t));
                        }
                    }
                    b.append_option(text);
                }
                columns.push(Arc::new(b.finish()));
            }
            Kind::Int => {
                let mut b = Int64Builder::new();
                for value in values {
                    b.append_option(value.and_then(Value::as_i64));
                }
                columns.push(Arc::new(b.finish()));
            }
            Kind::StrList => {
                let mut b = ListBuilder::new(StringBuilder::new());
                for value in values {
                    match value {
                        Some(Value::Array(items)) => {
                            for item in items {
                                b.values().append_option(text_of(Some(item)));
                            }
                            b.append(true);
                        }
                        None | Some(Value::Null) => b.append(false),
                        Some(other) => return Err(format!("{name}: a list, not {other}")),
                    }
                }
                columns.push(Arc::new(b.finish()));
            }
        }
    }
    let mut kw = StringBuilder::new();
    for found in &words {
        kw.append_value(found.join(" "));
    }
    columns.push(Arc::new(kw.finish()));
    let mut vectors = FixedSizeListBuilder::new(Float32Builder::new(), DIMENSION);
    for record in records {
        match &record.vector {
            Some(v) => {
                vectors.values().append_slice(v);
                vectors.append(true);
            }
            None => {
                for _ in 0..DIMENSION {
                    vectors.values().append_null();
                }
                vectors.append(false);
            }
        }
    }
    columns.push(Arc::new(vectors.finish()));
    RecordBatch::try_new(schema.arrow(), columns).map_err(|e| e.to_string())
}
