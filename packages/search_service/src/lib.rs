//! Knoria's search index on LanceDB: the service the Python adapter
//! (adapters/persistence/lance_search.py) invokes. One table per index and project, on an
//! S3 Express One Zone directory bucket with a DynamoDB commit lock.

pub mod filter;
pub mod schema;
pub mod store;
pub mod tokenize;
