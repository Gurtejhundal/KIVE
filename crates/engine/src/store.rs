use crate::reader::Analysis;
use crate::workspace::is_link;
use rusqlite::{
    params, Connection, OpenFlags, OptionalExtension, Transaction, TransactionBehavior,
};
use std::collections::BTreeMap;
use std::fs;
use std::path::Path;
use std::time::Duration;

const VERSION: &str = "python-flat-v2/ts-0.27.3/python-0.25.0/i64-v1";
const APPLICATION_ID: i64 = 0x4b453032;

pub struct Memo {
    pub signature: String,
    pub value: i64,
}
pub struct Fact {
    pub module: String,
    pub memo: Memo,
    pub edges: Vec<String>,
}

pub fn open(root: &Path, path: &Path) -> Result<Connection, String> {
    let absolute = std::path::absolute(path).map_err(|_| "invalid cache path")?;
    let parent = absolute
        .parent()
        .ok_or("expected a cache filename")?
        .canonicalize()
        .map_err(|_| "cache directory must exist")?;
    let path = parent.join(absolute.file_name().ok_or("expected a cache filename")?);
    if path.starts_with(root) {
        return Err("cache must be outside the workspace".into());
    }
    if let Ok(meta) = fs::symlink_metadata(&path) {
        if is_link(&meta) || !meta.is_file() {
            return Err("unsafe cache path".into());
        }
        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            if meta.nlink() != 1 {
                return Err("unsafe cache link".into());
            }
        }
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        let created = fs::OpenOptions::new()
            .create_new(true)
            .write(true)
            .mode(0o600)
            .open(&path);
        if let Err(err) = created {
            if err.kind() != std::io::ErrorKind::AlreadyExists {
                return Err(format!("cannot create cache: {err}"));
            }
        }
    }
    let flags = OpenFlags::SQLITE_OPEN_READ_WRITE
        | OpenFlags::SQLITE_OPEN_CREATE
        | OpenFlags::SQLITE_OPEN_NOFOLLOW;
    let conn = Connection::open_with_flags(path, flags).map_err(error)?;
    conn.busy_timeout(Duration::from_secs(10)).map_err(error)?;
    conn.execute_batch(
        "PRAGMA trusted_schema=OFF; PRAGMA foreign_keys=ON; PRAGMA synchronous=FULL;",
    )
    .map_err(error)?;
    Ok(conn)
}

pub fn error(err: rusqlite::Error) -> String {
    format!("SQLite cache error: {err}")
}

pub struct Store<'a> {
    pub tx: Transaction<'a>,
    scope: i64,
}

impl<'a> Store<'a> {
    pub fn begin(conn: &'a mut Connection, root: &Path, branch: &str) -> Result<Self, String> {
        // Serialize the observation and its publication across independent CLI processes.
        let tx = conn
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(error)?;
        let id: i64 = tx
            .query_row("PRAGMA application_id", [], |r| r.get(0))
            .map_err(error)?;
        if id == 0 {
            let objects: i64 = tx
                .query_row("SELECT count(*) FROM sqlite_schema", [], |r| r.get(0))
                .map_err(error)?;
            if objects != 0 {
                return Err("unrecognized SQLite database".into());
            }
            tx.execute_batch(include_str!("schema.sql"))
                .map_err(error)?;
            tx.pragma_update(None, "application_id", APPLICATION_ID)
                .map_err(error)?;
        } else if id != APPLICATION_ID {
            return Err("incompatible cache format".into());
        }
        let mut identity = blake3::Hasher::new();
        identity.update(root.as_os_str().as_encoded_bytes());
        #[cfg(unix)]
        {
            // SAFETY: geteuid takes no arguments and has no preconditions.
            identity.update(&unsafe { libc::geteuid() }.to_le_bytes());
        }
        #[cfg(windows)]
        for var in ["USERDOMAIN", "USERNAME", "USERPROFILE"] {
            identity.update(&[0]);
            identity.update(std::env::var_os(var).unwrap_or_default().as_encoded_bytes());
        }
        let workspace = identity.finalize().to_hex().to_string();
        tx.execute(
            "INSERT OR IGNORE INTO scopes(workspace,branch,verifier) VALUES(?1,?2,?3)",
            params![workspace, branch, VERSION],
        )
        .map_err(error)?;
        let scope = tx
            .query_row(
                "SELECT id FROM scopes WHERE workspace=?1 AND branch=?2 AND verifier=?3",
                params![workspace, branch, VERSION],
                |r| r.get(0),
            )
            .map_err(error)?;
        Ok(Self { tx, scope })
    }

    pub fn reset(self) -> Result<(), String> {
        self.tx
            .execute("DELETE FROM scopes WHERE id=?1", [self.scope])
            .map_err(error)?;
        self.tx.commit().map_err(error)
    }

    // Walk old edges before discarding any of them. A dirty memo can still
    // save arithmetic after verification, but its old proof is no longer live.
    pub fn invalidate(&self, changed: &[String]) -> rusqlite::Result<()> {
        if changed.is_empty() {
            return Ok(());
        }
        for module in changed {
            self.tx.execute(
                "WITH RECURSIVE affected(symbol) AS (
                    SELECT symbol FROM facts WHERE scope=?1 AND module=?2
                    UNION
                    SELECT e.consumer FROM edges e JOIN affected a ON e.input=a.symbol WHERE e.scope=?1
                )
                UPDATE facts SET dirty=1 WHERE scope=?1 AND symbol IN affected",
                params![self.scope,module])?;
            self.tx.execute(
                "DELETE FROM files WHERE scope=?1 AND module=?2",
                params![self.scope, module],
            )?;
        }
        self.tx.execute(
            "DELETE FROM edges WHERE scope=?1 AND consumer IN
            (SELECT symbol FROM facts WHERE scope=?1 AND dirty=1)",
            [self.scope],
        )?;
        Ok(())
    }

    pub fn digests(&self) -> rusqlite::Result<BTreeMap<String, String>> {
        let mut stmt = self
            .tx
            .prepare("SELECT module,digest FROM files WHERE scope=?1")?;
        let rows = stmt.query_map([self.scope], |r| Ok((r.get(0)?, r.get(1)?)))?;
        rows.collect()
    }

    pub fn analysis(&self, module: &str, digest: &str) -> Result<Option<Analysis>, String> {
        let row = self
            .tx
            .query_row(
                "SELECT analysis,checksum FROM files WHERE scope=?1 AND module=?2 AND digest=?3",
                params![self.scope, module, digest],
                |r| Ok((r.get::<_, Vec<u8>>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()
            .map_err(error)?;
        let Some((bytes, checksum)) = row else {
            return Ok(None);
        };
        if file_checksum(digest, &bytes) != checksum {
            return Err("corrupt cached analysis".into());
        }
        serde_json::from_slice(&bytes)
            .map(Some)
            .map_err(|_| "invalid cached analysis".into())
    }

    pub fn save_analysis(
        &self,
        module: &str,
        digest: &str,
        analysis: &Analysis,
    ) -> rusqlite::Result<()> {
        let bytes = serde_json::to_vec(analysis).unwrap();
        self.tx.execute(
            "INSERT INTO files(scope,module,digest,analysis,checksum) VALUES(?1,?2,?3,?4,?5)",
            params![
                self.scope,
                module,
                digest,
                bytes,
                file_checksum(digest, &bytes)
            ],
        )?;
        Ok(())
    }

    pub fn candidate(&self, key: &str) -> Result<Option<Memo>, String> {
        let row = self
            .tx
            .query_row(
                "SELECT signature,value,checksum FROM facts WHERE scope=?1 AND symbol=?2",
                params![self.scope, key],
                |row| {
                    Ok((
                        Memo {
                            signature: row.get(0)?,
                            value: row.get(1)?,
                        },
                        row.get::<_, String>(2)?,
                    ))
                },
            )
            .optional()
            .map_err(error)?;
        let Some((memo, checksum)) = row else {
            return Ok(None);
        };
        if memo.checksum() != checksum {
            return Err("corrupt cached fact".into());
        }
        Ok(Some(memo))
    }

    pub fn publish(&self, facts: &BTreeMap<String, Fact>) -> rusqlite::Result<()> {
        for (key, fact) in facts {
            let memo = &fact.memo;
            let updated = self.tx.execute(
                "INSERT INTO facts(scope,module,symbol,signature,value,checksum,dirty) VALUES(?1,?2,?3,?4,?5,?6,0)
                 ON CONFLICT(scope,symbol) DO UPDATE SET signature=excluded.signature,value=excluded.value,
                 checksum=excluded.checksum,dirty=0
                 WHERE facts.dirty=1 OR facts.signature<>excluded.signature",
                params![self.scope,fact.module,key,memo.signature,memo.value,memo.checksum()])?;
            if updated == 0 {
                continue;
            }
            self.tx.execute(
                "DELETE FROM edges WHERE scope=?1 AND consumer=?2",
                params![self.scope, key],
            )?;
            for (slot, input) in fact.edges.iter().enumerate() {
                self.tx.execute(
                    "INSERT INTO edges(scope,input,consumer,slot) VALUES(?1,?2,?3,?4)",
                    params![self.scope, input, key, slot as i64],
                )?;
            }
        }
        Ok(())
    }
}

fn file_checksum(digest: &str, bytes: &[u8]) -> String {
    blake3::Hasher::new()
        .update(digest.as_bytes())
        .update(bytes)
        .finalize()
        .to_hex()
        .to_string()
}
impl Memo {
    fn checksum(&self) -> String {
        file_checksum(&self.signature, &self.value.to_le_bytes())
    }
}
