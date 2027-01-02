use crate::reader::Analysis;
use crate::value::FactValue;
use crate::workspace::is_link;
use rusqlite::{
    params, Connection, OpenFlags, OptionalExtension, Transaction, TransactionBehavior,
};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::time::Duration;

pub const VERSION: &str = "python-flat-v5/ts-0.27.3/python-0.25.0/selective-v1";
const APPLICATION_ID: i64 = 0x4b453032;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FileId {
    dev: u64,
    ino: u64,
}

#[derive(Debug)]
pub struct CachedConn {
    path: PathBuf,
    id: FileId,
    conn: Connection,
}

pub struct Memo {
    pub signature: String,
    pub value: FactValue,
}
pub struct Fact {
    pub module: String,
    pub memo: Memo,
    pub edges: Vec<String>,
    pub needs_publish: bool,
}

pub fn validate_cache_path(root: &Path, path: &Path) -> Result<PathBuf, String> {
    Ok(validate_cache_path_with_id(root, path)?.0)
}

pub fn validate_cache_path_with_id(
    root: &Path,
    path: &Path,
) -> Result<(PathBuf, Option<FileId>), String> {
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
    let id = validate_regular(&path)?;
    for suffix in ["-journal", "-wal", "-shm"] {
        let mut sidecar = path.as_os_str().to_owned();
        sidecar.push(suffix);
        validate_regular(Path::new(&sidecar))?;
    }
    Ok((path, id))
}

// SQLite reopens paths itself. The cache directory must still be private
// and stable between this preflight and SQLite's own no-follow open.
fn validate_regular(path: &Path) -> Result<Option<FileId>, String> {
    let meta = match fs::symlink_metadata(path) {
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err("cannot inspect cache path".into()),
        Ok(m) => m,
    };
    if is_link(&meta) || !meta.is_file() {
        return Err("unsafe cache path".into());
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if !crate::workspace::single_link(&meta) {
            return Err("unsafe cache link".into());
        }
        Ok(Some(FileId {
            dev: meta.dev(),
            ino: meta.ino(),
        }))
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Storage::FileSystem::{
            GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION,
        };
        let file = fs::OpenOptions::new()
            .access_mode(0x0080) // FILE_READ_ATTRIBUTES (least privilege for link/id check)
            .custom_flags(0x0020_0000) // FILE_FLAG_OPEN_REPARSE_POINT
            .open(path)
            .map_err(|_| "cannot inspect cache file")?;
        let mut info = BY_HANDLE_FILE_INFORMATION::default();
        // SAFETY: file keeps its handle live; info is writable and aligned.
        let ok = unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut info) };
        if ok == 0 || info.nNumberOfLinks != 1 {
            return Err("unsafe cache link".into());
        }
        let ino = ((info.nFileIndexHigh as u64) << 32) | info.nFileIndexLow as u64;
        Ok(Some(FileId {
            dev: info.dwVolumeSerialNumber as u64,
            ino,
        }))
    }
}

#[cfg(windows)]
fn process_sid() -> Result<&'static [u8], String> {
    use std::sync::OnceLock;
    static SID: OnceLock<Vec<u8>> = OnceLock::new();
    if let Some(sid) = SID.get() {
        return Ok(sid.as_slice());
    }
    use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
    use windows_sys::Win32::{
        Security::{GetLengthSid, GetTokenInformation, TokenUser, TOKEN_QUERY, TOKEN_USER},
        System::Threading::{GetCurrentProcess, OpenProcessToken},
    };
    let mut handle = std::ptr::null_mut();
    // SAFETY: OpenProcessToken initializes a real handle on success. OwnedHandle
    // closes it on all paths. The aligned buffer outlives the embedded SID.
    let bytes = unsafe {
        if OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut handle) == 0 {
            return Err(format!("token error: {}", std::io::Error::last_os_error()));
        }
        let token = OwnedHandle::from_raw_handle(handle);
        let mut buffer = [0usize; 64];
        let mut length = 0;
        if GetTokenInformation(
            token.as_raw_handle(),
            TokenUser,
            buffer.as_mut_ptr().cast(),
            std::mem::size_of_val(&buffer) as u32,
            &mut length,
        ) == 0
        {
            return Err(format!(
                "token info error: {}",
                std::io::Error::last_os_error()
            ));
        }
        let sid = (*buffer.as_ptr().cast::<TOKEN_USER>()).User.Sid;
        std::slice::from_raw_parts(sid.cast::<u8>(), GetLengthSid(sid) as usize).to_vec()
    };
    let _ = SID.set(bytes);
    Ok(SID.get().expect("initialized").as_slice())
}

fn workspace_id(root: &Path) -> rusqlite::Result<String> {
    let mut identity = blake3::Hasher::new();
    identity.update(root.as_os_str().as_encoded_bytes());
    #[cfg(unix)]
    {
        // SAFETY: geteuid takes no arguments and has no preconditions.
        identity.update(&unsafe { libc::geteuid() }.to_le_bytes());
    }
    #[cfg(windows)]
    {
        identity.update(b"\0windows-token-sid-v1\0");
        identity.update(process_sid().map_err(|err| {
            rusqlite::Error::ToSqlConversionFailure(Box::new(std::io::Error::other(err)))
        })?);
    }
    Ok(identity.finalize().to_hex().to_string())
}

pub fn open(root: &Path, path: &Path) -> Result<Connection, String> {
    let (path, _) = validate_cache_path_with_id(root, path)?;
    open_validated(&path)
}

pub fn open_or_reuse(
    root: &Path,
    path: &Path,
    cached: Option<CachedConn>,
) -> Result<(Connection, PathBuf, Option<FileId>), String> {
    let (path, id) = validate_cache_path_with_id(root, path)?;
    if let (Some(c), Some(cur_id)) = (cached, id) {
        if c.path == path && c.id == cur_id {
            return Ok((c.conn, path, id));
        }
    }
    let conn = open_validated(&path)?;
    Ok((conn, path, id))
}

pub fn stash_conn(
    root: &Path,
    path: &Path,
    opened_id: Option<FileId>,
    conn: Connection,
) -> Option<CachedConn> {
    let (cur_path, cur_id) = validate_cache_path_with_id(root, path).ok()?;
    let id = cur_id?;
    if let Some(prev) = opened_id {
        if prev != id {
            return None;
        }
    }
    Some(CachedConn {
        path: cur_path,
        id,
        conn,
    })
}

fn open_validated(path: &Path) -> Result<Connection, String> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        let created = fs::OpenOptions::new()
            .create_new(true)
            .write(true)
            .mode(0o600)
            .open(path);
        if let Err(err) = created {
            if err.kind() != ErrorKind::AlreadyExists {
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

pub fn open_readonly(root: &Path, path: &Path) -> Result<Option<Connection>, String> {
    let path = validate_cache_path(root, path)?;
    match fs::symlink_metadata(&path) {
        Err(err) if err.kind() == ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err("cannot inspect cache path".into()),
        Ok(_) => {}
    }
    let flags = OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NOFOLLOW;
    let conn = Connection::open_with_flags(path, flags).map_err(error)?;
    conn.busy_timeout(Duration::from_secs(10)).map_err(error)?;
    conn.execute_batch("PRAGMA trusted_schema=OFF;")
        .map_err(error)?;
    Ok(Some(conn))
}

pub fn error(err: rusqlite::Error) -> String {
    format!("SQLite cache error: {err}")
}

pub struct Store<'a> {
    pub tx: Transaction<'a>,
    scope: i64,
    new_scope: bool,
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
        let workspace = workspace_id(root).map_err(error)?;
        let (scope, new_scope) = match tx
            .prepare_cached(
                "SELECT id FROM scopes WHERE workspace=?1 AND branch=?2 AND verifier=?3",
            )
            .map_err(error)?
            .query_row(params![workspace, branch, VERSION], |r| r.get(0))
            .optional()
            .map_err(error)?
        {
            Some(scope) => (scope, false),
            None => {
                tx.execute(
                    "INSERT OR IGNORE INTO scopes(workspace,branch,verifier) VALUES(?1,?2,?3)",
                    params![workspace, branch, VERSION],
                )
                .map_err(error)?;
                let id = tx
                    .query_row(
                        "SELECT id FROM scopes WHERE workspace=?1 AND branch=?2 AND verifier=?3",
                        params![workspace, branch, VERSION],
                        |r| r.get(0),
                    )
                    .map_err(error)?;
                (id, true)
            }
        };
        Ok(Self {
            tx,
            scope,
            new_scope,
        })
    }

    /// Read-only lookup of a cached `Analysis` from an existing DB without
    /// acquiring a write lock or modifying any table.
    pub fn analysis_ro(
        conn: &Connection,
        root: &Path,
        branch: &str,
        module: &str,
        digest: &str,
    ) -> Result<Option<Analysis>, String> {
        let tx = conn.unchecked_transaction().map_err(error)?;
        let id: i64 = tx
            .query_row("PRAGMA application_id", [], |r| r.get(0))
            .map_err(error)?;
        if id != APPLICATION_ID {
            return Ok(None);
        }
        let workspace = workspace_id(root).map_err(error)?;
        let Some(scope) = tx
            .prepare_cached(
                "SELECT id FROM scopes WHERE workspace=?1 AND branch=?2 AND verifier=?3",
            )
            .map_err(error)?
            .query_row(params![workspace, branch, VERSION], |r| r.get::<_, i64>(0))
            .optional()
            .map_err(error)?
        else {
            return Ok(None);
        };
        let row = tx
            .prepare_cached(
                "SELECT analysis,checksum FROM files WHERE scope=?1 AND module=?2 AND digest=?3",
            )
            .map_err(error)?
            .query_row(params![scope, module, digest], |r| {
                Ok((r.get::<_, Vec<u8>>(0)?, r.get::<_, String>(1)?))
            })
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

    pub fn reset(self) -> Result<(), String> {
        self.tx
            .execute("DELETE FROM scopes WHERE id=?1", [self.scope])
            .map_err(error)?;
        self.tx.commit().map_err(error)
    }

    // Walk old edges before discarding any of them. A dirty memo can still
    // save arithmetic after verification, but its old proof is no longer live.
    pub fn invalidate(&self, changed: &[String]) -> rusqlite::Result<usize> {
        if changed.is_empty() || self.new_scope {
            return Ok(0);
        }
        let mut invalidated = 0;
        for module in changed {
            invalidated += self.tx.prepare_cached("WITH RECURSIVE affected(symbol) AS (
                    SELECT symbol FROM facts WHERE scope=?1 AND module=?2
                    UNION
                    SELECT e.consumer FROM edges e JOIN affected a ON e.input=a.symbol WHERE e.scope=?1
                )
                UPDATE facts SET dirty=1 WHERE scope=?1 AND dirty=0 AND symbol IN affected")?.execute(
                params![self.scope,module])?;
            self.tx
                .prepare_cached("DELETE FROM files WHERE scope=?1 AND module=?2")?
                .execute(params![self.scope, module])?;
        }
        self.tx
            .prepare_cached(
                "DELETE FROM edges WHERE scope=?1 AND consumer IN
            (SELECT symbol FROM facts WHERE scope=?1 AND dirty=1)",
            )?
            .execute([self.scope])?;
        Ok(invalidated)
    }

    pub fn digest(&self, module: &str) -> rusqlite::Result<Option<String>> {
        self.tx
            .prepare_cached("SELECT digest FROM files WHERE scope=?1 AND module=?2")?
            .query_row(params![self.scope, module], |r| r.get(0))
            .optional()
    }

    pub fn digests(&self) -> rusqlite::Result<BTreeMap<String, String>> {
        let mut stmt = self
            .tx
            .prepare("SELECT module,digest FROM files WHERE scope=?1")?;
        let rows = stmt.query_map([self.scope], |r| Ok((r.get(0)?, r.get(1)?)))?;
        rows.collect()
    }

    /// Verify that a stored `files.analysis` blob exists and passes its BLAKE3
    /// checksum without paying JSON deserialization cost when L1 already holds
    /// the parsed `Analysis`.
    pub fn verify_analysis_checksum(&self, module: &str, digest: &str) -> Result<bool, String> {
        let row = self
            .tx
            .prepare_cached(
                "SELECT analysis,checksum FROM files WHERE scope=?1 AND module=?2 AND digest=?3",
            )
            .map_err(error)?
            .query_row(params![self.scope, module, digest], |r| {
                Ok((r.get::<_, Vec<u8>>(0)?, r.get::<_, String>(1)?))
            })
            .optional()
            .map_err(error)?;
        let Some((bytes, checksum)) = row else {
            return Ok(false);
        };
        if file_checksum(digest, &bytes) != checksum {
            return Err("corrupt cached analysis".into());
        }
        Ok(true)
    }

    pub fn analysis(&self, module: &str, digest: &str) -> Result<Option<Analysis>, String> {
        let row = self
            .tx
            .prepare_cached(
                "SELECT analysis,checksum FROM files WHERE scope=?1 AND module=?2 AND digest=?3",
            )
            .map_err(error)?
            .query_row(params![self.scope, module, digest], |r| {
                Ok((r.get::<_, Vec<u8>>(0)?, r.get::<_, String>(1)?))
            })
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
        self.tx
            .prepare_cached(
                "INSERT INTO files(scope,module,digest,analysis,checksum) VALUES(?1,?2,?3,?4,?5)",
            )?
            .execute(params![
                self.scope,
                module,
                digest,
                bytes,
                file_checksum(digest, &bytes)
            ])?;
        Ok(())
    }

    pub fn candidate(&self, key: &str) -> Result<Option<(Memo, bool)>, String> {
        let row = self
            .tx
            .prepare_cached(
                "SELECT signature,value,checksum,dirty FROM facts WHERE scope=?1 AND symbol=?2",
            )
            .map_err(error)?
            .query_row(params![self.scope, key], |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, String>(2)?,
                    row.get::<_, bool>(3)?,
                ))
            })
            .optional()
            .map_err(error)?;
        let Some((signature, value_json, checksum, dirty)) = row else {
            return Ok(None);
        };
        let value = FactValue::from_storage_json(&value_json)?;
        let memo = Memo { signature, value };
        if memo.checksum() != checksum {
            return Err("corrupt cached fact".into());
        }
        Ok(Some((memo, dirty)))
    }

    pub fn publish(&self, facts: &BTreeMap<String, Fact>) -> rusqlite::Result<()> {
        for (key, fact) in facts {
            // Clean, signature-matched rows would be no-op upserts. Dirty
            // rows must still refresh their positional edges, even on reuse.
            if !fact.needs_publish {
                continue;
            }
            let memo = &fact.memo;
            let value_json = memo.value.to_storage_json();
            let updated = self.tx.prepare_cached("INSERT INTO facts(scope,module,symbol,signature,value,checksum,dirty) VALUES(?1,?2,?3,?4,?5,?6,0)
                 ON CONFLICT(scope,symbol) DO UPDATE SET signature=excluded.signature,value=excluded.value,
                 checksum=excluded.checksum,dirty=0
                 WHERE facts.dirty=1 OR facts.signature<>excluded.signature")?.execute(
                params![self.scope,fact.module,key,memo.signature,value_json,memo.checksum()])?;
            if updated == 0 {
                continue;
            }
            self.tx
                .prepare_cached("DELETE FROM edges WHERE scope=?1 AND consumer=?2")?
                .execute(params![self.scope, key])?;
            for (slot, input) in fact.edges.iter().enumerate() {
                self.tx
                    .prepare_cached(
                        "INSERT INTO edges(scope,input,consumer,slot) VALUES(?1,?2,?3,?4)",
                    )?
                    .execute(params![self.scope, input, key, slot as i64])?;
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
        file_checksum(&self.signature, self.value.to_storage_json().as_bytes())
    }
}

pub struct CacheProvenance {
    pub cache_state: &'static str,
    pub cache_error: Option<String>,
    pub stored_modules: Vec<String>,
    pub added_modules: Vec<String>,
    pub modified_modules: Vec<String>,
    pub deleted_modules: Vec<String>,
    pub changed_modules: Vec<String>,
    pub stored_fact_count: u64,
    pub dirty_fact_count: u64,
    pub edge_count: u64,
    pub symbol_provenance: Option<crate::SymbolProvenance>,
}

impl CacheProvenance {
    pub fn empty(
        cache_state: &'static str,
        cache_error: Option<String>,
        live_modules: &[String],
        include_untracked_as_added: bool,
        symbol: Option<&str>,
    ) -> Self {
        let added_modules = if include_untracked_as_added {
            live_modules.to_vec()
        } else {
            Vec::new()
        };
        let changed_modules = added_modules.clone();
        let symbol_provenance = symbol.map(|sym| crate::SymbolProvenance {
            symbol: sym.to_owned(),
            candidate_state: "unavailable",
            unverified_candidate_only: true,
            signature: None,
            module_digest_status: "not_cached",
            affected_by_changes: None,
            direct_inputs: Vec::new(),
            direct_dependents: Vec::new(),
            transitive_dependents: Vec::new(),
            note: crate::PROVENANCE_NOTE,
        });
        Self {
            cache_state,
            cache_error,
            stored_modules: Vec::new(),
            added_modules,
            modified_modules: Vec::new(),
            deleted_modules: Vec::new(),
            changed_modules,
            stored_fact_count: 0,
            dirty_fact_count: 0,
            edge_count: 0,
            symbol_provenance,
        }
    }
}

fn is_busy_error(err: &rusqlite::Error) -> bool {
    matches!(
        err,
        rusqlite::Error::SqliteFailure(inner, _)
            if matches!(
                inner.code,
                rusqlite::ErrorCode::DatabaseBusy | rusqlite::ErrorCode::DatabaseLocked
            )
    )
}

pub fn read_provenance(
    conn: &Connection,
    root: &Path,
    branch: &str,
    live_digests: &BTreeMap<String, String>,
    symbol: Option<&str>,
) -> CacheProvenance {
    let live_modules: Vec<String> = live_digests.keys().cloned().collect();
    match read_provenance_inner(conn, root, branch, live_digests, symbol) {
        Ok(result) => result,
        Err(err) if is_busy_error(&err) => {
            CacheProvenance::empty("busy", Some(error(err)), &live_modules, false, symbol)
        }
        Err(err) => {
            CacheProvenance::empty("corrupt", Some(error(err)), &live_modules, false, symbol)
        }
    }
}

fn read_provenance_inner(
    conn: &Connection,
    root: &Path,
    branch: &str,
    live_digests: &BTreeMap<String, String>,
    symbol: Option<&str>,
) -> rusqlite::Result<CacheProvenance> {
    let live_modules: Vec<String> = live_digests.keys().cloned().collect();
    let tx = conn.unchecked_transaction()?;
    let id: i64 = tx.query_row("PRAGMA application_id", [], |r| r.get(0))?;
    if id == 0 {
        let objects: i64 = tx.query_row("SELECT count(*) FROM sqlite_schema", [], |r| r.get(0))?;
        let state = if objects == 0 {
            "uninitialized"
        } else {
            "incompatible"
        };
        let detail = (objects != 0).then(|| "unrecognized SQLite database".to_owned());
        return Ok(CacheProvenance::empty(
            state,
            detail,
            &live_modules,
            objects == 0,
            symbol,
        ));
    }
    if id != APPLICATION_ID {
        return Ok(CacheProvenance::empty(
            "incompatible",
            Some("incompatible cache format".into()),
            &live_modules,
            false,
            symbol,
        ));
    }
    let workspace = workspace_id(root)?;
    let scope: Option<i64> = tx
        .query_row(
            "SELECT id FROM scopes WHERE workspace=?1 AND branch=?2 AND verifier=?3",
            params![workspace, branch, VERSION],
            |r| r.get(0),
        )
        .optional()?;
    let Some(scope) = scope else {
        return Ok(CacheProvenance::empty(
            "scope_missing",
            None,
            &live_modules,
            true,
            symbol,
        ));
    };

    let mut stored_digests = BTreeMap::<String, String>::new();
    {
        let mut stmt = tx.prepare("SELECT module, digest FROM files WHERE scope=?1")?;
        let rows = stmt.query_map([scope], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
        })?;
        for row in rows {
            let (module, digest) = row?;
            stored_digests.insert(module, digest);
        }
    }
    let stored_modules: Vec<String> = stored_digests.keys().cloned().collect();
    let mut added_modules = Vec::new();
    let mut modified_modules = Vec::new();
    let mut deleted_modules = Vec::new();
    let mut changed_set = BTreeSet::new();

    for (name, digest) in live_digests {
        match stored_digests.get(name) {
            None => {
                added_modules.push(name.clone());
                changed_set.insert(name.clone());
            }
            Some(old) if old != digest => {
                modified_modules.push(name.clone());
                changed_set.insert(name.clone());
            }
            Some(_) => {}
        }
    }
    for name in stored_digests.keys() {
        if !live_digests.contains_key(name) {
            deleted_modules.push(name.clone());
            changed_set.insert(name.clone());
        }
    }

    let (stored_fact_count, dirty_fact_count): (i64, i64) = tx.query_row(
        "SELECT COUNT(*), COALESCE(SUM(dirty), 0) FROM facts WHERE scope=?1",
        [scope],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let edge_count: i64 =
        tx.query_row("SELECT COUNT(*) FROM edges WHERE scope=?1", [scope], |r| {
            r.get(0)
        })?;

    let symbol_provenance = if let Some(sym) = symbol {
        let fact_row: Option<(String, String, String, i64)> = tx
            .query_row(
                "SELECT signature, value, checksum, dirty FROM facts WHERE scope=?1 AND symbol=?2",
                params![scope, sym],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
            )
            .optional()?;
        let (candidate_state, signature) = match fact_row {
            None => ("absent", None),
            Some((sig, val_json, checksum, dirty)) => {
                match FactValue::from_storage_json(&val_json) {
                    Ok(val) => {
                        let memo = Memo {
                            signature: sig,
                            value: val,
                        };
                        if memo.checksum() != checksum {
                            ("corrupt", None)
                        } else if dirty != 0 {
                            ("dirty_candidate", Some(memo.signature))
                        } else {
                            ("clean_candidate", Some(memo.signature))
                        }
                    }
                    Err(_) => ("corrupt", None),
                }
            }
        };

        let module_name = sym.rsplit_once('.').map(|(m, _)| m).unwrap_or(sym);
        let module_digest_status = match (
            stored_digests.get(module_name),
            live_digests.get(module_name),
        ) {
            (None, _) => "not_cached",
            (Some(_), None) => "missing_on_disk",
            (Some(old), Some(cur)) if old == cur => "matches",
            (Some(_), Some(_)) => "modified",
        };

        let direct_inputs = {
            let mut stmt =
                tx.prepare("SELECT input FROM edges WHERE scope=?1 AND consumer=?2 ORDER BY slot")?;
            let rows = stmt.query_map(params![scope, sym], |r| r.get::<_, String>(0))?;
            rows.collect::<rusqlite::Result<Vec<_>>>()?
        };
        let direct_dependents = {
            let mut stmt = tx.prepare(
                "SELECT consumer FROM edges WHERE scope=?1 AND input=?2 ORDER BY consumer",
            )?;
            let rows = stmt.query_map(params![scope, sym], |r| r.get::<_, String>(0))?;
            rows.collect::<rusqlite::Result<Vec<_>>>()?
        };
        let transitive_dependents = {
            let mut stmt = tx.prepare(
                "WITH RECURSIVE downstream(symbol) AS (
                    SELECT consumer FROM edges WHERE scope=?1 AND input=?2
                    UNION
                    SELECT e.consumer FROM edges e JOIN downstream d ON e.input=d.symbol WHERE e.scope=?1
                )
                SELECT symbol FROM downstream ORDER BY symbol",
            )?;
            let rows = stmt.query_map(params![scope, sym], |r| r.get::<_, String>(0))?;
            rows.collect::<rusqlite::Result<Vec<_>>>()?
        };
        let upstream_symbols = {
            let mut stmt = tx.prepare(
                "WITH RECURSIVE upstream(symbol) AS (
                    SELECT input FROM edges WHERE scope=?1 AND consumer=?2
                    UNION
                    SELECT e.input FROM edges e JOIN upstream u ON e.consumer=u.symbol WHERE e.scope=?1
                )
                SELECT symbol FROM upstream",
            )?;
            let rows = stmt.query_map(params![scope, sym], |r| r.get::<_, String>(0))?;
            rows.collect::<rusqlite::Result<Vec<_>>>()?
        };

        let mut affected = candidate_state == "dirty_candidate"
            || candidate_state == "corrupt"
            || changed_set.contains(module_name);
        if !affected && !upstream_symbols.is_empty() {
            let dirty_symbols: BTreeSet<String> = {
                let mut stmt = tx.prepare("SELECT symbol FROM facts WHERE scope=?1 AND dirty=1")?;
                let rows = stmt.query_map([scope], |r| r.get::<_, String>(0))?;
                rows.collect::<rusqlite::Result<BTreeSet<_>>>()?
            };
            for up in &upstream_symbols {
                let up_mod = up.split_once('.').map(|(m, _)| m).unwrap_or(up);
                if changed_set.contains(up_mod) || dirty_symbols.contains(up) {
                    affected = true;
                    break;
                }
            }
        }

        Some(crate::SymbolProvenance {
            symbol: sym.to_owned(),
            candidate_state,
            unverified_candidate_only: true,
            signature,
            module_digest_status,
            affected_by_changes: Some(affected),
            direct_inputs,
            direct_dependents,
            transitive_dependents,
            note: crate::PROVENANCE_NOTE,
        })
    } else {
        None
    };

    Ok(CacheProvenance {
        cache_state: "present",
        cache_error: None,
        stored_modules,
        added_modules,
        modified_modules,
        deleted_modules,
        changed_modules: changed_set.into_iter().collect(),
        stored_fact_count: stored_fact_count.max(0) as u64,
        dirty_fact_count: dirty_fact_count.max(0) as u64,
        edge_count: edge_count.max(0) as u64,
        symbol_provenance,
    })
}
