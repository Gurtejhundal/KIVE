use crate::sensitive;
use crate::{Metrics, Stats};
use ignore::gitignore::GitignoreBuilder;
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, Metadata, OpenOptions};
use std::io::{self, Read};
use std::path::Path;

const MAX_ENTRIES: usize = 4096;
const MAX_MODULES: usize = 128;
const MAX_DIR_DEPTH: usize = 12;
const MAX_FILE: u64 = 256 * 1024;
const MAX_TOTAL: usize = 4 * 1024 * 1024;

pub(super) fn has_conflict(conflicts: &BTreeSet<String>, name: &str) -> bool {
    #[cfg(windows)]
    {
        conflicts.iter().any(|c| c.eq_ignore_ascii_case(name))
    }
    #[cfg(not(windows))]
    {
        conflicts.contains(name)
    }
}

#[derive(Default, PartialEq)]
pub struct Snapshot {
    /// Canonical module key -> (relative_path, source text).
    pub files: BTreeMap<String, (String, String)>,
    /// Explicitly restricted paths (never silently dropped; never hold secret values).
    pub restricted: BTreeMap<String, &'static str>,
    /// Directory / link paths that could shadow or make a module ambiguous.
    pub conflicts: BTreeSet<String>,
}

pub enum SelectedFile {
    Source {
        rel_path: String,
        text: String,
    },
    Restricted {
        rel_path: String,
        reason: &'static str,
    },
    Missing,
}

#[cfg(windows)]
pub fn is_link(meta: &Metadata) -> bool {
    use std::os::windows::fs::MetadataExt;
    meta.file_attributes() & 0x400 != 0 // FILE_ATTRIBUTE_REPARSE_POINT
}

#[cfg(not(windows))]
pub fn is_link(meta: &Metadata) -> bool {
    meta.is_symlink()
}

// A final-component no-follow open still accepts hard links. Check the
// opened handle before reading any bytes, including ignore rules and HEAD.
#[cfg(windows)]
pub(super) fn single_link(file: &fs::File) -> bool {
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Storage::FileSystem::{
        GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION,
    };
    let mut info = BY_HANDLE_FILE_INFORMATION::default();
    // SAFETY: the borrowed file keeps its handle live throughout this call,
    // and info is a writable, aligned output struct.
    let ok = unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut info) };
    ok != 0 && info.nNumberOfLinks == 1
}

#[cfg(unix)]
pub(super) fn single_link(meta: &Metadata) -> bool {
    use std::os::unix::fs::MetadataExt;
    meta.nlink() == 1
}

fn read_file(path: &Path, io: &mut Metrics, source: bool) -> Result<String, String> {
    let mut options = OpenOptions::new();
    options.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        options.custom_flags(0x0020_0000); // FILE_FLAG_OPEN_REPARSE_POINT
    }
    io.opens += 1;
    let file = options.open(path).map_err(|_| "cannot open file safely")?;
    io.metadata += 1;
    let meta = file.metadata().map_err(|_| "cannot inspect file")?;
    if is_link(&meta) || !meta.is_file() {
        return Err("expected a regular file".into());
    }
    #[cfg(windows)]
    {
        io.metadata += 1;
        if !single_link(&file) {
            return Err("unsafe file link".into());
        }
    }
    #[cfg(unix)]
    if !single_link(&meta) {
        return Err("unsafe file link".into());
    }
    let mut bytes = Vec::new();
    file.take(MAX_FILE + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| "read failed")?;
    if source {
        io.source_bytes += bytes.len();
    } else {
        io.control_reads += 1;
        io.control_bytes += bytes.len();
    }
    if bytes.len() as u64 > MAX_FILE {
        return Err("file size limit exceeded".into());
    }
    String::from_utf8(bytes).map_err(|_| "unsupported source encoding".into())
}

fn ignore_rules(root: &Path, io: &mut Metrics) -> Result<ignore::gitignore::Gitignore, String> {
    let mut builder = GitignoreBuilder::new(root);
    for file in [".gitignore", ".ignore"] {
        let path = root.join(file);
        io.metadata += 1;
        match fs::symlink_metadata(&path) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            Ok(meta) if meta.is_file() && !is_link(&meta) => {}
            _ => return Err("unsafe ignore file".into()),
        }
        for line in read_file(&path, io, false)?.lines() {
            builder
                .add_line(None, line)
                .map_err(|_| "invalid ignore rule")?;
        }
    }
    builder.build().map_err(|_| "invalid ignore rules".into())
}

fn skip_dir(name: &str) -> bool {
    matches!(
        name,
        ".git"
            | "__pycache__"
            | ".venv"
            | "venv"
            | "node_modules"
            | "target"
            | ".mypy_cache"
            | ".pytest_cache"
            | ".tox"
            | ".eggs"
    )
}

pub fn identifier(name: &str) -> bool {
    name.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
        && name.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
}

/// Convert a relative POSIX path into a canonical Python module key when valid.
/// Supports flat files (`foo.py` -> `foo`), package files (`pkg/mod.py` -> `pkg.mod`),
/// package roots (`pkg/__init__.py` -> `pkg`), and `src/` layouts
/// (`src/pkg/mod.py` -> `pkg.mod`, `src/pkg/__init__.py` -> `pkg`).
pub fn module_key_from_rel(rel_path: &str) -> Option<(String, bool)> {
    let stripped = rel_path.strip_suffix(".py")?;
    let mut parts: Vec<&str> = stripped.split('/').collect();
    if parts.is_empty() {
        return None;
    }
    if parts.len() >= 2 && parts[0] == "src" {
        parts.remove(0);
    }
    let is_package = parts.last() == Some(&"__init__") && parts.len() >= 2;
    if is_package {
        parts.pop();
    }
    if !parts.iter().all(|p| identifier(p)) {
        return None;
    }
    Some((parts.join("."), is_package))
}

// Enumerate exact names even on case-insensitive filesystems. A direct path
// probe alone could accept the wrong spelling or a Windows short-name alias.
pub struct Inventory<'a> {
    root: &'a Path,
    /// Directories (exact relative POSIX paths) observed during traversal.
    pub dirs: BTreeSet<String>,
    /// Canonical module key -> matching relative POSIX `.py` paths.
    module_paths: BTreeMap<String, Vec<String>>,
    /// Explicitly restricted paths detected during enumeration/reads.
    pub restricted: BTreeMap<String, &'static str>,
    // Lazily index only possible shadows, once per Windows observation.
    #[cfg(windows)]
    shadows: Option<BTreeMap<String, Vec<String>>>,
    ignore: ignore::gitignore::Gitignore,
    total: usize,
    modules: usize,
    limit: usize,
}

impl<'a> Inventory<'a> {
    pub fn open(root: &'a Path, large: bool, io: &mut Metrics) -> Result<Self, String> {
        let ignore = ignore_rules(root, io)?;
        let cap = if large { 20000 } else { MAX_ENTRIES };
        let mut dirs = BTreeSet::new();
        let mut module_paths: BTreeMap<String, Vec<String>> = BTreeMap::new();
        let mut restricted = BTreeMap::new();
        let mut stack = vec![(root.to_path_buf(), String::new(), 0usize)];
        let mut count = 0usize;

        while let Some((dir_path, rel_prefix, depth)) = stack.pop() {
            io.scans += 1;
            for entry in fs::read_dir(&dir_path).map_err(|_| "cannot read workspace")? {
                io.entries += 1;
                count += 1;
                if count > cap {
                    return Err("directory traversal limit exceeded".into());
                }
                let entry = entry.map_err(|_| "cannot inspect workspace entry")?;
                let Ok(name) = entry.file_name().into_string() else {
                    continue;
                };
                if skip_dir(&name) {
                    continue;
                }
                let rel = if rel_prefix.is_empty() {
                    name.clone()
                } else {
                    format!("{rel_prefix}/{name}")
                };
                io.metadata += 1;
                let meta = fs::symlink_metadata(entry.path())
                    .map_err(|_| "cannot inspect workspace entry")?;
                if is_link(&meta) {
                    // Record links in dirs/conflicts without following them.
                    dirs.insert(rel.clone());
                    continue;
                }
                if meta.is_dir() {
                    if ignore.matched_path_or_any_parents(&rel, true).is_ignore() {
                        continue;
                    }
                    dirs.insert(rel.clone());
                    if depth < MAX_DIR_DEPTH {
                        stack.push((entry.path(), rel, depth + 1));
                    }
                    continue;
                }
                if meta.is_file() {
                    if ignore.matched_path_or_any_parents(&rel, false).is_ignore() {
                        continue;
                    }
                    if let Some(reason) = sensitive::path_policy(&rel) {
                        restricted.insert(rel.clone(), reason);
                        continue;
                    }
                    if let Some((mod_key, _)) = module_key_from_rel(&rel) {
                        module_paths.entry(mod_key).or_default().push(rel);
                    }
                }
            }
        }
        for paths in module_paths.values_mut() {
            paths.sort_unstable();
        }
        Ok(Self {
            root,
            dirs,
            module_paths,
            restricted,
            #[cfg(windows)]
            shadows: None,
            ignore,
            total: 0,
            modules: 0,
            limit: if large { 10000 } else { MAX_MODULES },
        })
    }

    fn metadata(&self, rel: &str, io: &mut Metrics) -> Result<Metadata, String> {
        io.metadata += 1;
        fs::symlink_metadata(self.root.join(rel)).map_err(|_| "workspace changed".into())
    }

    pub fn is_shadowed_by_dir(&mut self, module: &str, rel_path: &str) -> Result<bool, String> {
        // Flat module `foo.py` shadowed by non-package dir `foo/`.
        // Package file `pkg/__init__.py` is expected to live inside dir `pkg/`.
        if rel_path.ends_with("/__init__.py") {
            return Ok(false);
        }
        let stem = rel_path.strip_suffix(".py").unwrap_or(rel_path);
        #[cfg(windows)]
        {
            let shadows = self.shadows.get_or_insert_with(|| {
                let mut map = BTreeMap::<String, Vec<String>>::new();
                for d in &self.dirs {
                    map.entry(d.to_ascii_lowercase())
                        .or_default()
                        .push(d.clone());
                }
                map
            });
            let check_stem = shadows.get(&stem.to_ascii_lowercase());
            let check_mod = shadows.get(&module.to_ascii_lowercase());
            let matches = check_stem
                .into_iter()
                .chain(check_mod)
                .flatten()
                .cloned()
                .collect::<BTreeSet<_>>();
            for d in matches {
                // Allow a package dir `pkg/` if the file itself is `src/pkg/...` or `pkg/...`
                if rel_path.starts_with(&format!("{d}/")) {
                    continue;
                }
                // Check if `d` is actually a symlink/reparse or directory conflicting with `stem`.
                if d.eq_ignore_ascii_case(stem) || d.eq_ignore_ascii_case(module) {
                    let meta = self.metadata(&d, &mut Metrics::default())?;
                    if meta.is_dir() || is_link(&meta) {
                        return Ok(true);
                    }
                }
            }
            Ok(false)
        }
        #[cfg(not(windows))]
        {
            if self.dirs.contains(stem) {
                return Ok(true);
            }
            if !rel_path.contains('/') && self.dirs.contains(module) {
                return Ok(true);
            }
            Ok(false)
        }
    }

    pub fn read_rel(&mut self, rel: &str, stats: &mut Stats) -> Result<SelectedFile, String> {
        if let Some(reason) = sensitive::path_policy(rel) {
            self.restricted.insert(rel.to_owned(), reason);
            return Ok(SelectedFile::Restricted {
                rel_path: rel.to_owned(),
                reason,
            });
        }
        if self
            .ignore
            .matched_path_or_any_parents(rel, false)
            .is_ignore()
        {
            return Ok(SelectedFile::Missing);
        }
        let meta = self.metadata(rel, &mut stats.io)?;
        if !meta.is_file() || is_link(&meta) {
            return Ok(SelectedFile::Missing);
        }
        let text = read_file(&self.root.join(rel), &mut stats.io, true)?;
        stats.files_read += 1;
        self.total += text.len();
        if self.total > MAX_TOTAL || self.modules >= self.limit {
            return Err("workspace traversal limit exceeded".into());
        }
        if let Some(reason) = sensitive::content_policy(&text) {
            self.restricted.insert(rel.to_owned(), reason);
            return Ok(SelectedFile::Restricted {
                rel_path: rel.to_owned(),
                reason,
            });
        }
        self.modules += 1;
        Ok(SelectedFile::Source {
            rel_path: rel.to_owned(),
            text,
        })
    }

    pub fn selected(&mut self, module: &str, stats: &mut Stats) -> Result<SelectedFile, String> {
        if !module.split('.').all(identifier) {
            return Ok(SelectedFile::Missing);
        }
        // Check explicit path restrictions matching this module key first.
        for rel in self.restricted.keys().cloned().collect::<Vec<_>>() {
            if let Some((k, _)) = module_key_from_rel(&rel) {
                if k == module {
                    return Ok(SelectedFile::Restricted {
                        rel_path: rel.clone(),
                        reason: self.restricted[&rel],
                    });
                }
            }
        }
        let Some(paths) = self.module_paths.get(module).cloned() else {
            return Ok(SelectedFile::Missing);
        };
        if paths.len() > 1 {
            return Err(format!("ambiguous module: {module}"));
        }
        let rel = &paths[0];
        let result = self.read_rel(rel, stats)?;
        if matches!(result, SelectedFile::Source { .. }) && self.is_shadowed_by_dir(module, rel)? {
            return Err(format!("ambiguous module: {module}"));
        }
        Ok(result)
    }
}

pub fn observe(root: &Path, large: bool, stats: &mut Stats) -> Result<Snapshot, String> {
    let mut view = Inventory::open(root, large, &mut stats.io)?;
    let mut snapshot = Snapshot {
        files: BTreeMap::new(),
        restricted: view.restricted.clone(),
        conflicts: view.dirs.clone(),
    };
    let keys: Vec<String> = view.module_paths.keys().cloned().collect();
    for module in keys {
        let paths = view.module_paths[&module].clone();
        if paths.len() > 1 {
            snapshot.conflicts.insert(module);
            continue;
        }
        let rel = paths[0].clone();
        match view.read_rel(&rel, stats)? {
            SelectedFile::Source { rel_path, text } => {
                snapshot.files.insert(module, (rel_path, text));
            }
            SelectedFile::Restricted { rel_path, reason } => {
                snapshot.restricted.insert(rel_path, reason);
            }
            SelectedFile::Missing => {}
        }
    }
    Ok(snapshot)
}

// A branch label partitions cache entries. Current bytes are still authoritative,
// including uncommitted edits and untracked files.
pub fn branch(root: &Path, io: &mut Metrics) -> Result<String, String> {
    for parent in root.ancestors() {
        let git = parent.join(".git");
        io.metadata += 1;
        match fs::symlink_metadata(&git) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            Ok(meta) if meta.is_dir() && !is_link(&meta) => {
                let head = read_file(&git.join("HEAD"), io, false)?;
                return Ok(blake3::hash(head.as_bytes()).to_hex().to_string());
            }
            _ => return Err("unsupported Git metadata layout, use --fresh".into()),
        }
    }
    Ok("unversioned".into())
}
