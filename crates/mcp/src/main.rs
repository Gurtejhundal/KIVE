mod server;

use clap::{Parser, ValueEnum};
use kive_core::validate_cache_path;
use rmcp::{transport::stdio_pipes, ServiceExt};
use server::{EvidenceMode, KiveMcpServer, KiveServerOptions};
use std::path::PathBuf;
use std::process::ExitCode;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, ValueEnum)]
enum EvidenceModeArg {
    /// Full evidence objects with BLAKE3 digests and 128-bit hex refs (default).
    #[default]
    Full,
    /// Compact [relative_path, line] tuples with session-scoped handles (requires --minimal; use op=a for full audit).
    Compact,
    /// Compact [relative_path, line, source] tuples with session-scoped handles (requires --minimal; use op=a for full audit).
    CompactSource,
}

impl From<EvidenceModeArg> for EvidenceMode {
    fn from(arg: EvidenceModeArg) -> Self {
        match arg {
            EvidenceModeArg::Full => EvidenceMode::Full,
            EvidenceModeArg::Compact => EvidenceMode::Compact,
            EvidenceModeArg::CompactSource => EvidenceMode::CompactSource,
        }
    }
}

#[derive(Parser)]
#[command(
    name = "kive-mcp",
    about = "KIVE | Read-only MCP stdio server for flat Python modules",
    version
)]
struct Cli {
    /// Directory containing the Python modules (operator-controlled workspace root)
    #[arg(long, default_value = ".")]
    root: PathBuf,
    /// SQLite file outside the workspace (omit for fresh mode)
    #[arg(long)]
    db: Option<PathBuf>,
    /// Bypass SQLite even if --db is set
    #[arg(long)]
    fresh: bool,
    /// Execution policy: fresh, persistent (requires --db), or memory, experimental auto or tiered (optional cache)
    #[arg(long)]
    strategy: Option<kive_core::Strategy>,
    /// Limit fact validation to reachable modules (other modules are outside the claim)
    #[arg(long)]
    scoped: bool,
    /// Allow 20,000 directory entries and 10,000 modules (4 MiB total unchanged)
    #[arg(long)]
    large_workspace: bool,
    /// Include detailed logical I/O counters (automatic for --scoped)
    #[arg(long)]
    metrics: bool,
    /// Omit non-essential diagnostics.stats unless --metrics is set (preserves all evidence and status fields)
    #[arg(long)]
    compact: bool,
    /// Experimental single-tool minimal MCP interface with progressive evidence refs (cannot combine with --compact)
    #[arg(long)]
    minimal: bool,
    /// Model-facing evidence serialization for --minimal (full, compact, compact-source; op=a always returns full audit evidence)
    #[arg(long, value_enum, default_value_t = EvidenceModeArg::Full)]
    evidence_mode: EvidenceModeArg,
    /// Default and maximum UTF-8 byte budget for serialized MCP tool payloads
    #[arg(long, default_value_t = 16384)]
    max_bytes: usize,
}

fn configure(cli: Cli) -> Result<KiveServerOptions, String> {
    if cli.max_bytes == 0 {
        return Err("--max-bytes must be at least 1".into());
    }
    if cli.minimal && cli.compact {
        return Err("--minimal cannot be combined with --compact".into());
    }
    let evidence_mode: EvidenceMode = cli.evidence_mode.into();
    if !cli.minimal && evidence_mode != EvidenceMode::Full {
        return Err("--evidence-mode compact/compact-source requires --minimal".into());
    }
    let root = cli
        .root
        .canonicalize()
        .map_err(|_| "cannot open workspace")?;
    if !root.is_dir() {
        return Err("workspace root must be a directory".into());
    }
    let db = match cli.db.as_deref().filter(|_| {
        !cli.fresh
            && !matches!(
                cli.strategy,
                Some(kive_core::Strategy::Fresh | kive_core::Strategy::Memory)
            )
    }) {
        Some(path) => Some(validate_cache_path(&root, path)?),
        None => None,
    };
    let session = kive_core::Session::new(
        root.clone(),
        db,
        kive_core::QueryOptions {
            scoped: cli.scoped,
            large_workspace: cli.large_workspace,
            metrics: cli.metrics,
        },
        cli.fresh,
        cli.strategy,
    )?;
    Ok(KiveServerOptions {
        root,
        session,
        large_workspace: cli.large_workspace,
        max_bytes: cli.max_bytes,
        metrics: cli.metrics,
        compact: cli.compact,
        minimal: cli.minimal,
        evidence_mode,
    })
}

#[tokio::main(flavor = "multi_thread", worker_threads = 2)]
async fn main() -> ExitCode {
    let options = match configure(Cli::parse()) {
        Ok(options) => options,
        Err(reason) => {
            eprintln!("kive-mcp startup error: {reason}");
            return ExitCode::FAILURE;
        }
    };
    let server = KiveMcpServer::new(options);
    let running = match server.serve(stdio_pipes()).await {
        Ok(running) => running,
        Err(err) => {
            eprintln!("kive-mcp initialization error: {err}");
            return ExitCode::FAILURE;
        }
    };
    if let Err(err) = running.waiting().await {
        eprintln!("kive-mcp runtime error: {err}");
        return ExitCode::FAILURE;
    }
    ExitCode::SUCCESS
}
