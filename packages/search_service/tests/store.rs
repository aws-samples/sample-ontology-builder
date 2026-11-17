//! The store against a local LanceDB directory: what the Python adapter relies on.

use std::time::Duration;

use knoria_search::filter::Filter;
use knoria_search::schema::Record;
use knoria_search::store::{self, Query};
use serde_json::json;

fn vector(at: usize) -> Vec<f32> {
    let mut v = vec![0.0f32; 1024];
    v[at] = 1.0;
    v
}

fn record(key: &str, fields: serde_json::Value, v: Option<Vec<f32>>) -> Record {
    serde_json::from_value(json!({"key": key, "fields": fields, "vector": v})).unwrap()
}

fn filter(v: serde_json::Value) -> Filter {
    serde_json::from_value(v).unwrap()
}

#[tokio::test]
async fn records_are_found_by_words_meaning_and_exact_names_under_the_filter() {
    let dir = tempfile::tempdir().unwrap();
    let db = lancedb::connect(dir.path().to_str().unwrap())
        .read_consistency_interval(Duration::ZERO)
        .execute()
        .await
        .unwrap();
    let index = "knowledge-v1";
    let written = store::put(&db, index, vec![
        record("p#metric#a", json!({"project_id": "p", "kind": "metric", "item_id": "dw.visits.return_rate",
            "required_tables": ["dw.visits"], "required_columns": ["dw.visits.uid"],
            "aliases": ["재방문율", "청솔지표"], "labels": "재방문율 / Return Visit Rate",
            "text": "한 번 이상 다시 찾은 사용자의 비율"}), Some(vector(0))),
        record("p#metric#b", json!({"project_id": "p", "kind": "metric", "item_id": "hr.salaries.total",
            "required_tables": ["hr.salaries"], "aliases": ["급여 총액"], "labels": "급여 총액",
            "text": "SM-X306B 보너스를 포함한 급여"}), Some(vector(1))),
    ]).await.unwrap();
    assert_eq!(written, 2);

    let scope = json!({"op": "eq", "field": "project_id", "value": "p"});
    let found = store::search(&db, index, serde_json::from_value::<Query>(json!({
        "filter": scope, "text": "재방문율 알려줘", "vector": vector(0),
        "exact": ["청솔지표"], "exact_fields": ["aliases"], "size": 5
    })).unwrap()).await.unwrap();
    assert_eq!(found.words.first().map(|h| h.key.as_str()), Some("p#metric#a"), "{:?}", found.words);
    assert_eq!(found.meaning.first().map(|h| h.key.as_str()), Some("p#metric#a"));
    assert!(found.meaning[0].score > 0.99);
    assert_eq!(found.exact.iter().map(|h| h.key.as_str()).collect::<Vec<_>>(), vec!["p#metric#a"]);
    assert!(found.words[0].fields.get("vector").is_none() && found.words[0].fields.get("keywords").is_none());

    // An identifier is found as written; a hidden table refuses every record needing it.
    let hidden = json!({"op": "all", "parts": [scope,
        {"op": "not", "part": {"op": "in", "field": "required_tables", "values": ["hr.salaries"]}}]});
    let words = store::search(&db, index, serde_json::from_value::<Query>(json!({
        "filter": {"op": "eq", "field": "project_id", "value": "p"}, "text": "SM-X306B", "size": 5
    })).unwrap()).await.unwrap();
    assert_eq!(words.words.first().map(|h| h.key.as_str()), Some("p#metric#b"));
    let refused = store::search(&db, index, serde_json::from_value::<Query>(json!({
        "filter": hidden, "text": "SM-X306B 급여", "vector": vector(1), "size": 5
    })).unwrap()).await.unwrap();
    assert!(refused.words.iter().chain(refused.meaning.iter()).all(|h| h.key != "p#metric#b"));

    // Put again replaces by key; visible sees writes at once; delete is free when absent.
    store::put(&db, index, vec![record("p#metric#b", json!({"project_id": "p", "kind": "metric",
        "item_id": "hr.salaries.total", "labels": "급여 합계", "text": "다른 정의"}), None)]).await.unwrap();
    let scope_f = filter(json!({"op": "eq", "field": "project_id", "value": "p"}));
    assert!(store::visible(&db, index, vec!["p#metric#a".into(), "p#metric#b".into()], &scope_f).await.unwrap());
    let renamed = store::search(&db, index, serde_json::from_value::<Query>(json!({
        "filter": {"op": "eq", "field": "project_id", "value": "p"}, "text": "급여 합계", "size": 5
    })).unwrap()).await.unwrap();
    assert_eq!(renamed.words[0].fields["labels"], json!("급여 합계"));
    store::delete(&db, index, vec!["p#metric#b".into(), "p#metric#gone".into(), "q#x".into()]).await.unwrap();
    assert!(!store::visible(&db, index, vec!["p#metric#b".into()], &scope_f).await.unwrap());

    // Another project's table is another table: never written, no hits.
    let other = store::search(&db, index, serde_json::from_value::<Query>(json!({
        "filter": {"op": "eq", "field": "project_id", "value": "q"}, "text": "재방문율", "size": 5
    })).unwrap()).await.unwrap();
    assert!(other.words.is_empty() && other.meaning.is_empty());
}

#[tokio::test]
async fn a_record_naming_a_field_of_no_index_is_refused() {
    let dir = tempfile::tempdir().unwrap();
    let db = lancedb::connect(dir.path().to_str().unwrap()).execute().await.unwrap();
    let wrong = store::put(&db, "knowledge-v1", vec![record("p#x", json!({"project_id": "p", "nope": 1}), None)]).await;
    assert!(wrong.unwrap_err().contains("no field"));
    let foreign = store::put(&db, "knowledge-v1", vec![record("q#x", json!({"project_id": "p"}), None)]).await;
    assert!(foreign.unwrap_err().contains("starts with its project_id"));
}

#[tokio::test]
async fn retokenizing_keeps_records_and_cuts_their_keywords_again() {
    let dir = tempfile::tempdir().unwrap();
    let db = lancedb::connect(dir.path().to_str().unwrap()).execute().await.unwrap();
    store::put(&db, "knowledge-v1", vec![record("p#t#a", json!({"project_id": "p", "kind": "term",
        "item_id": "역세권", "labels": "역세권", "text": "역에서 걸어서 10분"}), Some(vector(2)))]).await.unwrap();
    assert_eq!(store::retokenize(&db, "knowledge-v1", "p").await.unwrap(), 1);
    assert_eq!(store::retokenize(&db, "knowledge-v1", "nobody").await.unwrap(), 0);
    let found = store::search(&db, "knowledge-v1", serde_json::from_value::<Query>(json!({
        "filter": {"op": "eq", "field": "project_id", "value": "p"}, "text": "역세권이 좋은 곳",
        "vector": vector(2), "size": 5
    })).unwrap()).await.unwrap();
    assert_eq!(found.words.first().map(|h| h.key.as_str()), Some("p#t#a"));
    assert!(found.meaning[0].score > 0.99);
}

