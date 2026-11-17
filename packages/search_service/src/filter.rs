//! The filter language (application/search/search_index.py: Eq, In, All, AnyOf, Not) as
//! one SQL predicate over an index's columns. A list column passes Eq/In when any of its
//! values does, as a keyword array does in OpenSearch; "every value allowed" is said by
//! the caller as Not(In(...)) over the refused ones. Columns are checked against the
//! index's schema and every value is a quoted literal: no caller's words become SQL.

use serde::Deserialize;
use serde_json::Value;

use crate::schema::{IndexSchema, Kind};

#[derive(Deserialize, Debug, Clone)]
#[serde(tag = "op", rename_all = "lowercase")]
pub enum Filter {
    Eq { field: String, value: Value },
    In { field: String, values: Vec<Value> },
    All { parts: Vec<Filter> },
    Any { parts: Vec<Filter> },
    Not { part: Box<Filter> },
}

fn literal(value: &Value, kind: Kind) -> Result<String, String> {
    match (kind, value) {
        (Kind::Int, Value::Number(n)) if n.is_i64() => Ok(n.to_string()),
        (Kind::Int, other) => Err(format!("not an integer: {other}")),
        (_, Value::String(s)) => Ok(format!("'{}'", s.replace('\'', "''"))),
        (_, Value::Number(n)) => Ok(format!("'{n}'")),
        (_, other) => Err(format!("not a value: {other}")),
    }
}

fn column(schema: &IndexSchema, field: &str) -> Result<(String, Kind), String> {
    if field == crate::schema::KEY {
        return Ok((format!("`{field}`"), Kind::Str));
    }
    let kind = schema
        .kind(field)
        .ok_or_else(|| format!("{}: no field {field}", schema.name))?;
    Ok((format!("`{field}`"), kind))
}

pub fn sql(schema: &IndexSchema, filter: &Filter) -> Result<String, String> {
    Ok(match filter {
        Filter::Eq { field, value } => {
            let (name, kind) = column(schema, field)?;
            let item = if kind == Kind::StrList { Kind::Str } else { kind };
            let v = literal(value, item)?;
            if kind == Kind::StrList {
                format!("array_has({name}, {v})")
            } else {
                format!("{name} = {v}")
            }
        }
        Filter::In { field, values } => {
            let (name, kind) = column(schema, field)?;
            if values.is_empty() {
                return Ok("FALSE".into());
            }
            let item = if kind == Kind::StrList { Kind::Str } else { kind };
            let listed = values
                .iter()
                .map(|v| literal(v, item))
                .collect::<Result<Vec<_>, _>>()?
                .join(", ");
            if kind == Kind::StrList {
                format!("array_has_any({name}, make_array({listed}))")
            } else {
                format!("{name} IN ({listed})")
            }
        }
        Filter::All { parts } if parts.is_empty() => "TRUE".into(),
        Filter::All { parts } => parts
            .iter()
            .map(|p| sql(schema, p).map(|s| format!("({s})")))
            .collect::<Result<Vec<_>, _>>()?
            .join(" AND "),
        Filter::Any { parts } if parts.is_empty() => "FALSE".into(),
        Filter::Any { parts } => parts
            .iter()
            .map(|p| sql(schema, p).map(|s| format!("({s})")))
            .collect::<Result<Vec<_>, _>>()?
            .join(" OR "),
        // A record with no value for the field is not refused by Not: a missing list holds
        // no refused value (COALESCE keeps NOT of a NULL from dropping the row).
        Filter::Not { part } => format!("NOT COALESCE(({}), FALSE)", sql(schema, part)?),
    })
}

/// The project a filter is over: every search and visibility check names exactly one, at
/// the top (Eq on project_id, alone or in an All), which picks the project's table.
pub fn project(filter: &Filter) -> Option<String> {
    match filter {
        Filter::Eq { field, value: Value::String(p) } if field == "project_id" => Some(p.clone()),
        Filter::All { parts } => parts.iter().find_map(|p| match p {
            Filter::Eq { field, value: Value::String(v) } if field == "project_id" => Some(v.clone()),
            _ => None,
        }),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::schema::KNOWLEDGE;

    fn parse(v: serde_json::Value) -> Filter {
        serde_json::from_value(v).unwrap()
    }

    #[test]
    fn a_hidden_table_is_refused_on_a_list_column_and_values_are_quoted() {
        let f = parse(serde_json::json!({"op": "all", "parts": [
            {"op": "eq", "field": "project_id", "value": "p'x"},
            {"op": "not", "part": {"op": "in", "field": "required_tables", "values": ["hr.salaries"]}}
        ]}));
        assert_eq!(
            sql(&KNOWLEDGE, &f).unwrap(),
            "(`project_id` = 'p''x') AND (NOT COALESCE((array_has_any(`required_tables`, make_array('hr.salaries'))), FALSE))"
        );
        assert_eq!(project(&f).as_deref(), Some("p'x"));
    }

    #[test]
    fn an_unknown_field_is_refused() {
        let f = parse(serde_json::json!({"op": "eq", "field": "x; DROP", "value": "a"}));
        assert!(sql(&KNOWLEDGE, &f).is_err());
    }
}
