//! Shared types for the proposed static integer pilot.
//! Implementations must validate evidence before returning a verified answer.

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Query {
    pub workspace: String,
    pub symbol: String,
    pub revision: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Evidence {
    pub relative_path: String,
    pub line: usize,
    pub digest: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Claim {
    pub query: Query,
    pub value: i64,
    pub primary: Evidence,
    pub inputs: Vec<Evidence>,
    pub verifier_version: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Answer {
    Verified(Claim),
    Unknown { reason: String },
}

pub trait Reader {
    fn locate(&self, query: &Query) -> Result<Vec<Evidence>, String>;
}

pub trait KnowledgeStore {
    fn candidate(&self, query: &Query) -> Result<Option<Claim>, String>;
    fn save(&mut self, claim: &Claim) -> Result<(), String>;
}

pub trait Revalidator {
    fn check(&self, query: &Query, prior: Option<&Claim>, sources: &[Evidence]) -> Answer;
}

impl Answer {
    /// Unknown answers never expose a cached integer.
    ///
    /// ```
    /// use kive_contracts::Answer;
    /// let missing = Answer::Unknown { reason: "deleted input".into() };
    /// assert_eq!(missing.value(), None);
    /// ```
    pub fn value(&self) -> Option<i64> {
        match self {
            Self::Verified(claim) => Some(claim.value),
            Self::Unknown { .. } => None,
        }
    }
}
