//! Typed immutable constant values for `python-flat-v4`.
//!
//! Booleans never coerce to integers, and tuples never serialize ambiguously
//! as mutable JSON lists. Plain integers, booleans, and strings serialize as
//! native JSON scalars for full compatibility with existing MCP clients.

use serde::{Deserialize, Deserializer, Serialize, Serializer};

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum FactValue {
    Int(i64),
    Bool(bool),
    Str(String),
    Tuple(Vec<FactValue>),
}

impl FactValue {
    pub fn is_int(&self) -> bool {
        matches!(self, Self::Int(_))
    }

    pub fn scope_label(&self) -> &'static str {
        match self {
            Self::Int(_) => "static_integer_expression",
            Self::Bool(_) => "static_boolean_constant",
            Self::Str(_) => "static_string_expression",
            Self::Tuple(_) => "static_tuple_constant",
        }
    }

    pub fn selective_scope_label(&self) -> &'static str {
        match self {
            Self::Int(_) => "selective_static_integer_expression",
            Self::Bool(_) => "selective_static_boolean_constant",
            Self::Str(_) => "selective_static_string_expression",
            Self::Tuple(_) => "selective_static_tuple_constant",
        }
    }

    pub fn as_i64(&self) -> Option<i64> {
        match self {
            Self::Int(v) => Some(*v),
            _ => None,
        }
    }

    /// Unambiguous tagged JSON representation stored in SQLite and hashed in
    /// `Memo::checksum()`, guaranteeing `Bool(true)` never aliases `Int(1)`.
    pub fn to_storage_json(&self) -> String {
        #[derive(Serialize)]
        #[serde(tag = "k", content = "v")]
        enum Tagged<'a> {
            #[serde(rename = "i")]
            Int(i64),
            #[serde(rename = "b")]
            Bool(bool),
            #[serde(rename = "s")]
            Str(&'a str),
            #[serde(rename = "t")]
            Tuple(Vec<Tagged<'a>>),
        }
        fn wrap(v: &FactValue) -> Tagged<'_> {
            match v {
                FactValue::Int(i) => Tagged::Int(*i),
                FactValue::Bool(b) => Tagged::Bool(*b),
                FactValue::Str(s) => Tagged::Str(s),
                FactValue::Tuple(items) => Tagged::Tuple(items.iter().map(wrap).collect()),
            }
        }
        serde_json::to_string(&wrap(self)).expect("serializable FactValue")
    }

    pub fn from_storage_json(raw: &str) -> Result<Self, String> {
        #[derive(Deserialize)]
        #[serde(tag = "k", content = "v")]
        enum Tagged {
            #[serde(rename = "i")]
            Int(i64),
            #[serde(rename = "b")]
            Bool(bool),
            #[serde(rename = "s")]
            Str(String),
            #[serde(rename = "t")]
            Tuple(Vec<Tagged>),
        }
        fn unwrap(t: Tagged) -> FactValue {
            match t {
                Tagged::Int(i) => FactValue::Int(i),
                Tagged::Bool(b) => FactValue::Bool(b),
                Tagged::Str(s) => FactValue::Str(s),
                Tagged::Tuple(items) => FactValue::Tuple(items.into_iter().map(unwrap).collect()),
            }
        }
        serde_json::from_str::<Tagged>(raw)
            .map(unwrap)
            .map_err(|_| "corrupt cached value".into())
    }
}

impl Serialize for FactValue {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        match self {
            Self::Int(v) => serializer.serialize_i64(*v),
            Self::Bool(b) => serializer.serialize_bool(*b),
            Self::Str(s) => serializer.serialize_str(s),
            Self::Tuple(items) => {
                #[derive(Serialize)]
                struct TupleWire<'a> {
                    #[serde(rename = "type")]
                    kind: &'static str,
                    items: &'a [FactValue],
                }
                TupleWire {
                    kind: "tuple",
                    items,
                }
                .serialize(serializer)
            }
        }
    }
}

impl<'de> Deserialize<'de> for FactValue {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let v = serde_json::Value::deserialize(deserializer)?;
        from_wire_value(v).map_err(serde::de::Error::custom)
    }
}

fn from_wire_value(v: serde_json::Value) -> Result<FactValue, &'static str> {
    match v {
        serde_json::Value::Bool(b) => Ok(FactValue::Bool(b)),
        serde_json::Value::Number(n) => {
            n.as_i64().map(FactValue::Int).ok_or("expected i64 integer")
        }
        serde_json::Value::String(s) => Ok(FactValue::Str(s)),
        serde_json::Value::Object(mut obj) => {
            if obj.get("type").and_then(|t| t.as_str()) == Some("tuple") {
                if let Some(serde_json::Value::Array(items)) = obj.remove("items") {
                    if obj.len() == 1 {
                        let parsed = items
                            .into_iter()
                            .map(from_wire_value)
                            .collect::<Result<Vec<_>, _>>()?;
                        return Ok(FactValue::Tuple(parsed));
                    }
                }
            }
            Err("invalid tuple object")
        }
        _ => Err("unsupported fact value"),
    }
}
