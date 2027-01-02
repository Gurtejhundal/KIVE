use crate::{Metrics, Stats};
use ignore::gitignore::GitignoreBuilder;
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, Metadata, OpenOptions};
use std::io::{self, Read};
use std::path::Path;

const MAX_ENTRIES: usize = 4096;
const MAX_MODULES: usize = 128;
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
    pub files: BTreeMap<String, String>,
    pub conflicts: BTreeSet<String>,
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

fn sensitive(name: &str) -> bool {
    let lower = name.to_ascii_lowercase();
    [
        "secret",
        "credential",
        "password",
        "api_key",
        "private_key",
        "access_token",
    ]
    .iter()
    .any(|part| lower.contains(part))
}

pub fn identifier(name: &str) -> bool {
    name.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
        && name.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
}

// Enumerate exact names even on case-insensitive filesystems. A direct path
// probe alone could accept the wrong spelling or a Windows short-name alias.
pub struct Inventory<'a> {
    root: &'a Path,
    entries: Vec<String>,
    // Lazily index only possible shadows, once per Windows observation.
    // Retain exact spellings, including distinct case variants.
    #[cfg(windows)]
    shadows: Option<BTreeMap<String, Vec<usize>>>,
    ignore: ignore::gitignore::Gitignore,
    total: usize,
    modules: usize,
    limit: usize,
}

impl<'a> Inventory<'a> {
    pub fn open(root: &'a Path, large: bool, io: &mut Metrics) -> Result<Self, String> {
        let ignore = ignore_rules(root, io)?;
        let mut entries = Vec::new();
        io.scans += 1;
        let cap = if large { 20000 } else { MAX_ENTRIES };
        for (index, entry) in fs::read_dir(root)
            .map_err(|_| "cannot read workspace")?
            .enumerate()
        {
            io.entries += 1;
            if index >= cap {
                return Err("directory traversal limit exceeded".into());
            }
            let entry = entry.map_err(|_| "cannot inspect workspace entry")?;
            if let Ok(name) = entry.file_name().into_string() {
                entries.push(name);
            }
        }
        // Most local Windows directories already arrive ordered. One sort
        // also keeps full observation deterministic without per-node allocation.
        entries.sort_unstable();
        entries.dedup();
        Ok(Self {
            root,
            entries,
            #[cfg(windows)]
            shadows: None,
            ignore,
            total: 0,
            modules: 0,
            limit: if large { 10000 } else { MAX_MODULES },
        })
    }

    fn metadata(&self, name: &str, io: &mut Metrics) -> Result<Metadata, String> {
        io.metadata += 1;
        fs::symlink_metadata(self.root.join(name)).map_err(|_| "workspace changed".into())
    }

    // Both policies apply identical eligibility, exclusion and read limits.
    fn source(&mut self, name: &str, stats: &mut Stats) -> Result<Option<String>, String> {
        let Some(module) = name.strip_suffix(".py") else {
            return Ok(None);
        };
        if !identifier(module) || sensitive(module) || self.ignore.matched(name, false).is_ignore()
        {
            return Ok(None);
        }
        let text = read_file(&self.root.join(name), &mut stats.io, true)?;
        stats.files_read += 1;
        self.total += text.len();
        if self.total > MAX_TOTAL || self.modules >= self.limit {
            return Err("workspace traversal limit exceeded".into());
        }
        if sensitive(&text) {
            return Ok(None);
        }
        self.modules += 1;
        Ok(Some(text))
    }

    pub fn selected(&mut self, module: &str, stats: &mut Stats) -> Result<Option<String>, String> {
        let name = format!("{module}.py");
        if !identifier(module) || self.entries.binary_search(&name).is_err() {
            return Ok(None);
        }
        let meta = self.metadata(&name, &mut stats.io)?;
        if !meta.is_file() || is_link(&meta) {
            return Ok(None);
        }
        let source = self.source(&name, stats)?;
        if source.is_some() {
            #[cfg(windows)]
            let indices = self
                .shadows
                .get_or_insert_with(|| {
                    let mut shadows = BTreeMap::<String, Vec<usize>>::new();
                    for (i, entry) in self.entries.iter().enumerate() {
                        if identifier(entry) {
                            shadows
                                .entry(entry.to_ascii_lowercase())
                                .or_default()
                                .push(i);
                        }
                    }
                    shadows
                })
                .get(&module.to_ascii_lowercase())
                .cloned()
                .unwrap_or_default();
            #[cfg(not(windows))]
            let indices = self
                .entries
                .binary_search_by(|s| s.as_str().cmp(module))
                .ok();
            for &i in indices.as_slice() {
                let other = self.metadata(&self.entries[i], &mut stats.io)?;
                if other.is_dir() || is_link(&other) {
                    return Err(format!("ambiguous module: {module}"));
                }
            }
        }
        Ok(source)
    }
}

pub fn observe(root: &Path, large: bool, stats: &mut Stats) -> Result<Snapshot, String> {
    let mut view = Inventory::open(root, large, &mut stats.io)?;
    let mut snapshot = Snapshot::default();
    for name in std::mem::take(&mut view.entries) {
        let meta = view.metadata(&name, &mut stats.io)?;
        if meta.is_dir() || is_link(&meta) {
            snapshot.conflicts.insert(name);
        } else if meta.is_file() {
            if let Some(source) = view.source(&name, stats)? {
                snapshot
                    .files
                    .insert(name[..name.len() - 3].to_owned(), source);
            }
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
