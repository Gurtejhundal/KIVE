# KIVE M5 local pilot

This is a small Windows CPU feasibility test, preserved from the merged KIVE tree [c391c61](https://github.com/Gurtejhundal/KIVE/commit/c391c618b3ce92ab20ee2ff26a70048c7514f212). The KIVE release executable digest matched the [offline comparison](../review-699b6b1.md). No paid provider was invoked and the repository's provider gate is unchanged.

## Method

Ollama 0.40.26 served Qwen2.5-Coder 1.5B Q4_K_M on CPU via loopback with cloud disabled. The manifest digest is in each run's metadata. Only generated Python fixtures were visible to the local model. The orchestrator generated a JSON schema of available actions, asked the model to select an action, executed the allowlisted action and supplied the result as compact JSON. File reads were limited to two known synthetic paths. KIVE was queried over stdio. No analyzed code was run. This constrained agent tests reading and arithmetic with the symbol known in advance. It does not test selection from an unrestricted coding agent's tools.

One shuffled five-arm block per phase, with fixed seed 5368945, temperature 0, six CPU threads, 4096-token context, 48-token generation cap per call and up to four calls per task. The model was preloaded. Each task started with a fresh chat, while the file cache and KIVE sessions persisted within each run. Each arm had an independent workspace. The actions required at least one tool call. This setup used schema-constrained [Ollama chat](https://docs.ollama.com/api/chat) and a local action dispatcher. It did not send an MCP server's complete tool definitions or host instructions to the model.

The first two queries used `MINUTES = 30`. The edit set it to 45, then deletion removed settings.py. The assignment was always `TTL_SECONDS = MINUTES * 60`. Expected answers were 1800, 1800, 2700, then null. The oracle was withheld from the model. File cache hits required matching BLAKE3 of current bytes. Cached replies were still returned to the model. Fresh and persistent used scoped inspect_fact. Minimal tiered used inline evidence. Each successful KIVE result was checked against the expected value, evidence paths, live hashes, byte spans, source and lines. File grounding checks required visiting both files. In the raw data, `grounded` measures evidence availability and `correct` measures the final answer. Require both for success.

## Measured runs

Counts are sums of Ollama's prompt_eval_count and eval_count over all calls in each four-question block. They include previous turns re-sent to chat. They do not estimate billable usage or distinguish cached prompt work. Seconds are median elapsed wall time per question including model turns and tool execution. Initialization and preload are excluded.

### Initial run

[Metadata](m5-ollama-pilot/meta.json) · [Full trace](m5-ollama-pilot/results.jsonl)

| Arm | Correct with evidence | Edited answer | Model calls | Prompt count | Generated count | Seconds |
|---|---:|---:|---:|---:|---:|---:|
| Traditional file reads | 3/4 | 16200 | 12 | 1779 | 209 | 2.08 |
| File cache | 3/4 | 16200 | 12 | 1779 | 209 | 2.08 |
| KIVE Fresh | 4/4 | 2700 | 8 | 2870 | 184 | 4.16 |
| KIVE Persistent | 4/4 | 2700 | 8 | 3094 | 184 | 4.60 |
| KIVE Minimal Tiered | 4/4 | 2700 | 8 | 2083 | 184 | 3.40 |

After the edit, both file arms read the current 45 and the multiplier 60. The incorrect final value 16200 therefore cannot be attributed to stale source. The file cache recorded four hits. Persistent KIVE reused three facts on the repeat and zero on the edit. All five arms abstained on deletion.

### Sensitivity run

[Metadata](m5-ollama-clean/meta.json) · [Full trace](m5-ollama-clean/results.jsonl)

The agent produced numbers in an unused field during all 28 tool selections despite the instruction to use null. Tool execution ignored these numbers. The first conversation retained the original assistant messages. The second replaced the unused value with null in assistant history before returning each tool result. Traces preserve the actual model output in both runs. This is an exploratory control prompted by the first observation. The two runs are not independent replicates.

| Arm | Correct with evidence | Edited answer | Model calls | Prompt count | Generated count | Seconds |
|---|---:|---:|---:|---:|---:|---:|
| Traditional file reads | 4/4 | 2700 | 12 | 1695 | 165 | 1.68 |
| File cache | 4/4 | 2700 | 12 | 1695 | 165 | 1.66 |
| KIVE Fresh | 4/4 | 2700 | 8 | 2794 | 181 | 3.31 |
| KIVE Persistent | 4/4 | 2700 | 8 | 3018 | 173 | 4.50 |
| KIVE Minimal Tiered | 4/4 | 2700 | 8 | 2001 | 177 | 2.65 |

The apparent accuracy gap disappeared in the sensitivity run. All 40 observations across both runs had current inputs. Each file arm took three model calls per task and each KIVE arm took two. Minimal tiered had the lowest prompt count among the three KIVE profiles. The file arms had lower prompt counts and median times than any KIVE arm. Fewer calls are expected with a tool that bundles dependency resolution. They do not demonstrate a general agent improvement.

## Limits and next experiment

The task was deliberately small, with two files, one edit, one deletion, one model, a fixed target and a constrained action menu. Repeated prompt prefixes and CPU contention can affect wall time. The setup excludes unassisted discovery, long conversations, real project scale and billing. Native versus KIVE also changes what the model must compute. Test multiple randomized tasks, larger graphs and blind source discovery before drawing conclusions. Standardize tool history and distinguish the cost of returning evidence from the benefit of computing a verified answer.

## Reproduction

Scripts and traces in this folder are local snapshots. The runnable copies live in the ignored target directory and use the verified portable CPU distribution of Ollama for Windows and a local model under target/ollama-local. To restore the scripts, copy the three Python files here into target next to the Ollama folder. From the repository root, with the release build present, run the commands below with new output names. No installation or service was added to system startup.

```powershell
uv run --no-project --python 3.12 --with blake3==1.0.12 python target/kive_pilot.py rerun-original
uv run --no-project --python 3.12 --with blake3==1.0.12 python target/kive_pilot_clean.py rerun-sensitivity
```

The runner checks the exact model digest and uses only 127.0.0.1 port 11439. The portable runtime and model are temporary and may be removed by cargo clean. The installer archive and temporary local server keys were removed after the runs. The repository benchmark remains mock-only.
