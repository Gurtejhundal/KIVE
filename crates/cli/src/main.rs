use clap::{Parser, Subcommand};
use kive_core::{reset_cache, Request, Response, Session, Strategy};
use std::io::{self, Write};
use std::path::PathBuf;
use std::process::ExitCode;

#[derive(Parser)]
#[command(
    about = "KIVE | Inspect flat Python modules without executing them",
    version
)]
struct Cli {
    /// Directory containing the Python modules
    #[arg(long, default_value = ".", global = true)]
    root: PathBuf,
    /// SQLite file outside the workspace (omit for a fresh query)
    #[arg(long, global = true)]
    db: Option<PathBuf>,
    /// Bypass SQLite, even if --db is set
    #[arg(long, global = true)]
    fresh: bool,
    /// Execution policy: fresh, persistent (requires --db), or experimental auto (optional cache)
    #[arg(long, global = true)]
    strategy: Option<Strategy>,
    /// Limit fact validation to reachable modules (other modules are outside the claim)
    #[arg(long, global = true)]
    scoped: bool,
    /// Allow 20,000 directory entries and 10,000 modules (4 MiB total unchanged)
    #[arg(long, global = true)]
    large_workspace: bool,
    /// Write JSON counters to stderr
    #[arg(long, global = true)]
    stats: bool,
    /// Maximum UTF-8 output size, including JSON and final newline
    #[arg(long, default_value_t = 16384, global = true)]
    max_bytes: usize,
    #[command(subcommand)]
    operation: Operation,
}

#[derive(Subcommand)]
enum Operation {
    /// Return exact declarations and optional direct-call hints
    FindSource {
        query: String,
        #[arg(long, default_value_t = 0)]
        depth: u8,
    },
    /// Evaluate a module.NAME static integer declaration
    InspectFact { symbol: String },
    /// Clear this workspace's current branch and verifier partition
    CacheReset,
}

fn main() -> ExitCode {
    let cli = Cli::parse();
    let request = match &cli.operation {
        Operation::FindSource { query, depth } => Request::FindSource {
            query,
            depth: *depth,
        },
        Operation::InspectFact { symbol } => Request::InspectFact { symbol },
        Operation::CacheReset => {
            if cli.strategy.is_some() {
                eprintln!("cache-reset does not accept --strategy");
                return ExitCode::FAILURE;
            }
            let Some(path) = cli.db.as_deref().filter(|_| !cli.fresh) else {
                eprintln!("cache-reset requires --db and cannot use --fresh");
                return ExitCode::FAILURE;
            };
            return match reset_cache(&cli.root, path) {
                Ok(()) => ExitCode::SUCCESS,
                Err(reason) => {
                    eprintln!("{reason}");
                    ExitCode::FAILURE
                }
            };
        }
    };
    let session = match Session::new(
        cli.root,
        cli.db,
        kive_core::QueryOptions {
            scoped: cli.scoped,
            large_workspace: cli.large_workspace,
            metrics: cli.stats,
        },
        cli.fresh,
        cli.strategy,
    ) {
        Ok(session) => session,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::FAILURE;
        }
    };
    let (response, stats, _) = session.query(request);
    if cli.stats {
        eprintln!("{}", serde_json::to_string(&stats).unwrap());
    }
    let mut success = matches!(
        response,
        Response::Verified { .. } | Response::Source { .. }
    );
    let mut output = serde_json::to_vec_pretty(&response).expect("serializable response");
    if output.len() >= cli.max_bytes {
        success = false;
        output = serde_json::to_vec(&Response::Unknown {
            reason: format!("insufficient budget: need {} bytes", output.len() + 1),
        })
        .expect("serializable error");
        if output.len() >= cli.max_bytes {
            eprintln!("insufficient budget for error response");
            return ExitCode::FAILURE;
        }
    }
    output.push(b'\n');
    if io::stdout().lock().write_all(&output).is_err() || !success {
        return ExitCode::FAILURE;
    }
    ExitCode::SUCCESS
}
