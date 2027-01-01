# Takeover audit reproductions (2027-01-01)

Raw outputs were written strictly under ignored paths (`target/takeover-m4-repro/` and `target/takeover-m41-heldout/`). Archived reports ([m4-results.md](m4-results.md) and [m4.1-results.md](m4.1-results.md)) and their CSVs remain untouched.

## Environment

- Windows 11 (`x86_64-pc-windows-gnu`), Rust `1.101.0`, Cargo `1.101.0`, `rustfmt 1.12.0-stable`, `clippy 0.1.101`
- Python `3.12.16` via `uv` (`mcp==2.4.1`, `jsonschema==4.26.0`, `blake3==1.0.12`)
- Binaries built from the uncommitted takeover tree at `HEAD 58774bf`:
  - `target/debug/kive.exe`: `64,264,037` bytes
  - `target/debug/kive-mcp.exe`: `132,820,412` bytes
  - `target/release/kive.exe`: `10,265,072` bytes
  - `target/release/kive-mcp.exe`: `17,946,907` bytes
- Linux and macOS were unavailable locally and remain unverified for M3, M4, and M4.1.

## Preserved archive integrity

- `.cache/pre-audit-m3/source.tar` SHA-256: `EFD91A10F234994689F9F5F81783BDAAFE9CA3357E946446F37235DB9C86D42E` (`444,928` bytes, matches `docs/m3-audit.md`)
- `.cache/pre-m41/source.tar` SHA-256: `85AB13E7DCB4E893F5FB721F70699BF0D46FFC7F321F119E6551F60E5296126E` (`1,392,640` bytes, matches `docs/benchmarks/m4.1-results.md`)
- CSV row counts confirmed: `m4/raw.csv` = `4,488`, `m4/edits.csv` = `1,100`, `m4.1/raw.csv` = `10,455`, `m4.1/extra.csv` = `33`, `m4.1/original.csv` = `4,488`, `m4.1/pilot.csv` = `1,200`, `m4.1/safety.csv` = `813`, `m4.1/m41-profile.csv` = `200`, `m4.1/m41-transport.csv` = `126`, `m4.1/m41-fixedtransport.csv` = `126`.

## Fresh M4 suite reproduction (`benchmarks/m4.py --out target/takeover-m4-repro`)

Uses the current release binaries (which include M4.1 fixed-path optimizations, unlike the historical M4 archive). All deterministic counters matched the archived M4 report exactly; timings reflect the current optimized build and host load.

| Workload | Fresh med ms / reads / bytes | Full med ms / reads / bytes | Scoped med ms / reads / bytes | Verified / Unknown |
|---|---|---|---|---|
| `mixed100` (CLI) | `17.54` / `980` / `61,900` | `22.66` / `980` / `61,900` | `21.56` / `380` / `18,468` | `60` / `40` |
| `mixed1000` (MCP) | `2.29` / `9,650` / `621,264` | `6.07` / `9,650` / `621,264` | `5.24` / `3,800` / `186,670` | `600` / `400` |
| `10_sparse_repeat` | `3.48` / `200` / `4,820` | `4.36` / `200` / `4,820` | `2.34` / `40` / `660` | `10` / `0` |
| `10_dense_repeat` | `4.28` / `200` / `21,380` | `5.23` / `200` / `21,380` | `5.36` / `200` / `21,380` | `10` / `0` |
| `100_sparse_repeat` | `26.44` / `2,000` / `49,820` | `27.67` / `2,000` / `49,820` | `2.50` / `40` / `660` | `10` / `0` |
| `100_dense_repeat` | `30.78` / `2,000` / `221,900` | `29.18` / `2,000` / `221,900` | `5.45` / `200` / `21,380` | `10` / `0` |
| `1000_sparse_repeat` | `263.56` / `20,000` / `516,020` | `263.30` / `20,000` / `516,020` | `3.15` / `40` / `660` | `10` / `0` |
| `1000_dense_repeat` | `295.75` / `20,000` / `2,308,100` | `276.38` / `20,000` / `2,308,100` | `6.07` / `200` / `21,380` | `10` / `0` |
| `10000_sparse_repeat` | `2,683.27` / `100,000` / `2,670,010` | `2,683.08` / `100,000` / `2,670,010` | `8.74` / `20` / `330` | `5` / `0` |
| `10000_dense_repeat` | `3,031.99` / `100,000` / `11,990,050` | `2,831.68` / `100,000` / `11,990,050` | `11.58` / `100` / `10,690` | `5` / `0` |

## Fresh M4.1 held-out reproduction (`benchmarks/m41.py --suite heldout --out target/takeover-m41-heldout`)

`n = 432` held-out queries across seeds `156139` and `864197` (`3,024` total suite rows including warm-ups/setup). All verified rows matched expectations with zero stale answers.

| Metric | Archived M4.1 (`docs/benchmarks/m4.1/summary.json`) | Takeover rerun (`target/takeover-m41-heldout`) |
|---|---:|---:|
| Fresh median / total ms | `7.83` / `3,992.6` | `6.84` / `3,846.5` |
| Persistent median / total ms | `3.84` / `3,004.4` | `3.61` / `2,749.1` |
| Auto median / total ms | `4.27` / `3,102.1` | `5.14` / `2,970.0` |
| Oracle median / total ms | `3.67` / `2,185.7` | `3.41` / `2,075.6` |
| Auto accuracy / slower choices | `80.8%` / `83` | `74.07%` / `112` |
| Fresh / persistent selections | `207` / `225` | `250` / `182` |
| Strategy switches | `63` | `49` |
| Selection median µs / direct overhead share | `2.60` / `0.045%` | `2.50` / `0.0446%` |
| Choice / actual wall regret vs oracle | `30.9%` / `41.9%` | `30.97%` / `43.09%` |
| Auto median gap vs best fixed | `+11.2%` | `+42.44%` |

This rerun reinforces keeping `--strategy auto` experimental and opt-in: timing sensitivity around the hardcoded entry threshold shifted 43 more queries from `persistent` to `fresh`, widening both the cumulative gap vs `persistent` (`+3.3%` → `+8.0%`) and the median gap (`+11.2%` → `+42.44%`). Do not tune coefficients on these held-out seeds.
