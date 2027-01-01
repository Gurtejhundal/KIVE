use ignore::gitignore::GitignoreBuilder;
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, Metadata, OpenOptions};
use std::io::{self, Read};
use std::path::Path;

const MAX_ENTRIES: usize = 4096;
const MAX_MODULES: usize = 128;
const MAX_FILE: u64 = 256 * 1024;
const MAX_TOTAL: usize = 4 * 1024 * 1024;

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

// All callers pass a single directory entry under the selected root.
fn read_file(path: &Path) -> Result<String, String> {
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
    let file = options.open(path).map_err(|_| "cannot open file safely")?;
    let meta = file.metadata().map_err(|_| "cannot inspect file")?;
    if is_link(&meta) || !meta.is_file() {
        return Err("expected a regular file".into());
    }
    let mut bytes = Vec::new();
    file.take(MAX_FILE + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| "read failed")?;
    if bytes.len() as u64 > MAX_FILE {
        return Err("file size limit exceeded".into());
    }
    String::from_utf8(bytes).map_err(|_| "unsupported source encoding".into())
}

fn ignore_rules(root: &Path) -> Result<ignore::gitignore::Gitignore, String> {
    let mut builder = GitignoreBuilder::new(root);
    for file in [".gitignore", ".ignore"] {
        let path = root.join(file);
        match fs::symlink_metadata(&path) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            Ok(meta) if meta.is_file() && !is_link(&meta) => {}
            _ => return Err("unsafe ignore file".into()),
        }
        for line in read_file(&path)?.lines() {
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

pub fn observe(root: &Path, stats: &mut crate::Stats) -> Result<Snapshot, String> {
    let ignore = ignore_rules(root)?;
    let mut snapshot = Snapshot::default();
    let mut total = 0;
    for (index, entry) in fs::read_dir(root)
        .map_err(|_| "cannot read workspace")?
        .enumerate()
    {
        if index >= MAX_ENTRIES {
            return Err("directory traversal limit exceeded".into());
        }
        let entry = entry.map_err(|_| "cannot inspect workspace entry")?;
        let Ok(name) = entry.file_name().into_string() else {
            continue;
        };
        let meta = fs::symlink_metadata(entry.path()).map_err(|_| "workspace changed")?;
        if meta.is_dir() || is_link(&meta) {
            snapshot.conflicts.insert(name);
            continue;
        }
        let Some(module) = name.strip_suffix(".py") else {
            continue;
        };
        if !meta.is_file()
            || !identifier(module)
            || sensitive(module)
            || ignore.matched(&name, false).is_ignore()
        {
            continue;
        }
        let text = read_file(&entry.path())?;
        stats.files_read += 1;
        total += text.len();
        if total > MAX_TOTAL || snapshot.files.len() >= MAX_MODULES {
            return Err("workspace traversal limit exceeded".into());
        }
        // Reject the whole file to avoid leaking a marked credential through an excerpt.
        if !sensitive(&text) {
            snapshot.files.insert(module.to_owned(), text);
        }
    }
    Ok(snapshot)
}
// A branch label partitions cache entries. Current bytes are still authoritative,
// including uncommitted edits and untracked files.
pub fn branch(root: &Path) -> Result<String, String> {
    for parent in root.ancestors() {
        let git = parent.join(".git");
        match fs::symlink_metadata(&git) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            Ok(meta) if meta.is_dir() && !is_link(&meta) => {
                let head = read_file(&git.join("HEAD"))?;
                return Ok(blake3::hash(head.as_bytes()).to_hex().to_string());
            }
            _ => return Err("unsupported Git metadata layout, use --fresh".into()),
        }
    }
    Ok("unversioned".into())
}
