use kive_core::{provenance_with_limit, ProvenanceResponse, Request, Response};
use rmcp::{
    handler::server::common::reject_cursor,
    handler::server::tool::schema_for_input,
    model::{
        CallToolRequestMethod, CallToolRequestParams, CallToolResponse, CallToolResult,
        ContentBlock, Implementation, JsonObject, ListToolsResult, PaginatedRequestParams,
        ServerCapabilities, ServerConfig, Tool, ToolAnnotations,
    },
    service::RequestContext,
    ErrorData as McpError, RoleServer, ServerHandler,
};
use schemars::JsonSchema;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{HashMap, VecDeque};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use tokio::sync::Semaphore;

pub const TOOL_FIND_SOURCE: &str = "find_source";
pub const TOOL_INSPECT_FACT: &str = "inspect_fact";
pub const TOOL_INSPECT_PROVENANCE: &str = "inspect_provenance";
pub const TOOL_MINIMAL_KIVE: &str = "kive";
const MAX_CONCURRENT_QUERIES: usize = 8;
const MAX_EVIDENCE_REFS: usize = 256;

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum EvidenceMode {
    #[default]
    Full,
    Compact,
    CompactSource,
}

#[derive(Debug, Clone)]
struct RefEntry {
    workspace: PathBuf,
    symbol: String,
    value: kive_core::FactValue,
    digests: Vec<(String, String)>,
}

struct EvidenceRefs {
    session_prefix: String,
    next_seq: u64,
    entries: HashMap<String, RefEntry>,
    order: VecDeque<String>,
}

fn session_id(mut value: u128) -> String {
    const ALPHABET: &[u8; 62] = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";
    let mut buf = vec![b'0'; 22];
    for idx in (0..buf.len()).rev() {
        buf[idx] = ALPHABET[(value % 62) as usize];
        value /= 62;
    }
    String::from_utf8(buf).expect("ASCII base62")
}

impl EvidenceRefs {
    fn new() -> Self {
        let mut bytes = [0u8; 16];
        // Best-effort OS randomness for session prefix; insert() also fails closed if empty.
        let prefix = if getrandom::fill(&mut bytes).is_ok() {
            session_id(u128::from_be_bytes(bytes))
        } else {
            String::new()
        };
        Self {
            session_prefix: prefix,
            next_seq: 0,
            entries: HashMap::new(),
            order: VecDeque::new(),
        }
    }

    fn insert(
        &mut self,
        workspace: PathBuf,
        symbol: String,
        value: kive_core::FactValue,
        digests: Vec<(String, String)>,
        compact_handle: bool,
    ) -> Result<String, McpError> {
        let id = if compact_handle {
            // A 22-digit prefix represents all 128 random bits. Sequence
            // numbers never wrap. Across sessions uniqueness is probabilistic.
            // Both recovery operations still revalidate
            // live bytes and full BLAKE3 digests against the authoritative workspace.
            if self.session_prefix.is_empty() {
                return Err(McpError::internal_error(
                    "cannot allocate evidence reference",
                    None,
                ));
            }
            self.next_seq = self
                .next_seq
                .checked_add(1)
                .ok_or_else(|| McpError::internal_error("evidence reference exhausted", None))?;
            format!("{}-{}", self.session_prefix, self.next_seq)
        } else {
            // Default full mode preserves the existing 128-bit CSPRNG hex ID format.
            let mut bytes = [0; 16];
            getrandom::fill(&mut bytes).map_err(|_| {
                McpError::internal_error("cannot allocate evidence reference", None)
            })?;
            format!("k{:032x}", u128::from_le_bytes(bytes))
        };
        if self.entries.contains_key(&id) {
            return Err(McpError::internal_error(
                "duplicate evidence reference",
                None,
            ));
        }
        self.entries.insert(
            id.clone(),
            RefEntry {
                workspace,
                symbol,
                value,
                digests,
            },
        );
        self.order.push_back(id.clone());
        while self.entries.len() > MAX_EVIDENCE_REFS {
            if let Some(oldest) = self.order.pop_front() {
                self.entries.remove(&oldest);
            }
        }
        Ok(id)
    }

    fn get(&self, id: &str, workspace: &PathBuf) -> Option<RefEntry> {
        self.entries
            .get(id)
            .filter(|entry| &entry.workspace == workspace)
            .cloned()
    }

    fn remove(&mut self, id: &str) {
        self.entries.remove(id);
        if let Some(pos) = self.order.iter().position(|k| k == id) {
            self.order.remove(pos);
        }
    }
}

#[derive(Debug)]
pub struct KiveServerOptions {
    pub root: PathBuf,
    pub session: kive_core::Session,
    pub max_bytes: usize,
    pub large_workspace: bool,
    pub metrics: bool,
    pub compact: bool,
    pub minimal: bool,
    pub evidence_mode: EvidenceMode,
}

#[derive(Clone)]
pub struct KiveMcpServer {
    options: Arc<KiveServerOptions>,
    tools: Arc<Vec<Tool>>,
    permits: Arc<Semaphore>,
    writer: Arc<Semaphore>,
    refs: Arc<Mutex<EvidenceRefs>>,
}

#[derive(Debug, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
struct FindSourceParams {
    /// ASCII identifier or qualified module.NAME symbol (max 256 bytes).
    query: String,
    /// Direct-call hint traversal depth (0 to 8). Defaults to 0.
    #[serde(default)]
    #[schemars(range(min = 0, max = 8))]
    depth: u8,
    /// Optional UTF-8 byte budget for the serialized JSON payload (content[0].text / structuredContent), not the full JSON-RPC envelope.
    #[serde(default)]
    #[schemars(range(min = 1))]
    max_bytes: Option<usize>,
}

#[derive(Debug, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
struct InspectFactParams {
    /// Qualified ASCII symbol in module.NAME form (max 256 bytes).
    symbol: String,
    /// Optional UTF-8 byte budget for the serialized JSON payload (content[0].text / structuredContent), not the full JSON-RPC envelope.
    #[serde(default)]
    #[schemars(range(min = 1))]
    max_bytes: Option<usize>,
}

#[derive(Debug, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
struct InspectProvenanceParams {
    /// Optional qualified ASCII symbol in module.NAME form to inspect candidate state and edges.
    #[serde(default)]
    symbol: Option<String>,
    /// Optional UTF-8 byte budget for the serialized JSON payload (content[0].text / structuredContent), not the full JSON-RPC envelope.
    #[serde(default)]
    #[schemars(range(min = 1))]
    max_bytes: Option<usize>,
}

#[derive(Debug, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
struct MinimalParams {
    #[serde(default)]
    q: Option<String>,
    #[serde(default)]
    op: Option<MinimalOp>,
    #[serde(default)]
    #[schemars(range(min = 0, max = 8))]
    d: u8,
    #[serde(default)]
    e: bool,
}

#[derive(Debug, Clone, Copy, Default, Deserialize, JsonSchema)]
#[serde(rename_all = "lowercase")]
enum MinimalOp {
    #[default]
    F,
    S,
    E,
    A,
    P,
}

impl KiveMcpServer {
    pub fn new(options: KiveServerOptions) -> Self {
        let tools = if options.minimal {
            vec![build_minimal_tool(options.evidence_mode)]
        } else {
            vec![
                build_find_source_tool(options.compact, options.metrics),
                build_inspect_fact_tool(options.compact, options.metrics),
                build_inspect_provenance_tool(options.compact),
            ]
        };
        Self {
            options: Arc::new(options),
            tools: Arc::new(tools),
            writer: Arc::new(Semaphore::new(1)),
            permits: Arc::new(Semaphore::new(MAX_CONCURRENT_QUERIES)),
            refs: Arc::new(Mutex::new(EvidenceRefs::new())),
        }
    }

    async fn acquire_permit(&self) -> Result<tokio::sync::OwnedSemaphorePermit, McpError> {
        Arc::clone(&self.permits)
            .acquire_owned()
            .await
            .map_err(|_| McpError::internal_error("server shutting down", None))
    }

    // IMMEDIATE transactions already serialize writers. Acquire the single
    // writer permit only when the planned strategy will actually touch SQLite.
    async fn writer_permit(
        &self,
        selected: kive_core::Strategy,
    ) -> Result<Option<tokio::sync::OwnedSemaphorePermit>, McpError> {
        if selected != kive_core::Strategy::Persistent || self.options.session.db().is_none() {
            return Ok(None);
        }
        Arc::clone(&self.writer)
            .acquire_owned()
            .await
            .map(Some)
            .map_err(|_| McpError::internal_error("server shutting down", None))
    }

    fn resolve_budget(&self, requested: Option<usize>) -> Result<usize, McpError> {
        let budget = requested.unwrap_or(self.options.max_bytes);
        if budget == 0 {
            return Err(McpError::invalid_params(
                "max_bytes must be at least 1",
                None,
            ));
        }
        if budget > self.options.max_bytes {
            return Err(McpError::invalid_params(
                format!(
                    "requested max_bytes ({budget}) exceeds server limit ({})",
                    self.options.max_bytes
                ),
                None,
            ));
        }
        Ok(budget)
    }

    fn build_query_diagnostics(
        &self,
        meta: &kive_core::QueryMeta,
        stats: &kive_core::Stats,
        budget: usize,
    ) -> Value {
        if self.options.compact && !self.options.metrics {
            return json!({
                "mode": meta.mode,
                "verifier_version": meta.verifier_version,
                "branch": meta.branch,
                "max_bytes": budget,
                "payload_bytes": 0,
            });
        }
        json!({
            "mode": meta.mode,
            "verifier_version": meta.verifier_version,
            "branch": meta.branch,
            "max_bytes": budget,
            "payload_bytes": 0,
            "stats": stats,
        })
    }

    async fn run_find_source(
        &self,
        arguments: Option<JsonObject>,
    ) -> Result<CallToolResponse, McpError> {
        let params: FindSourceParams = parse_params(arguments, true)?;
        let budget = self.resolve_budget(params.max_bytes)?;
        let plan = self.options.session.plan(&Request::FindSource {
            query: &params.query,
            depth: params.depth,
        });
        let writer = self.writer_permit(plan.selected()).await?;
        let permit = self.acquire_permit().await?;
        let options = Arc::clone(&self.options);
        let (response, stats, meta) = tokio::task::spawn_blocking(move || {
            let _permits = (permit, writer);
            let req = Request::FindSource {
                query: &params.query,
                depth: params.depth,
            };
            options.session.execute_plan(req, plan)
        })
        .await
        .map_err(|_| McpError::internal_error("query worker failed", None))?;

        let is_success = matches!(response, Response::Source { .. });
        let mut body = serde_json::to_value(&response)
            .map_err(|_| McpError::internal_error("response serialization failed", None))?;
        let diagnostics = self.build_query_diagnostics(&meta, &stats, budget);
        body.as_object_mut()
            .expect("response serializes as JSON object")
            .insert("diagnostics".into(), diagnostics);
        Ok(finish_with_budget(body, is_success, budget))
    }

    async fn run_inspect_fact(
        &self,
        arguments: Option<JsonObject>,
    ) -> Result<CallToolResponse, McpError> {
        let params: InspectFactParams = parse_params(arguments, true)?;
        let budget = self.resolve_budget(params.max_bytes)?;
        let plan = self.options.session.plan(&Request::InspectFact {
            symbol: &params.symbol,
        });
        let writer = self.writer_permit(plan.selected()).await?;
        let permit = self.acquire_permit().await?;
        let options = Arc::clone(&self.options);
        let (response, stats, meta) = tokio::task::spawn_blocking(move || {
            let _permits = (permit, writer);
            let req = Request::InspectFact {
                symbol: &params.symbol,
            };
            options.session.execute_plan(req, plan)
        })
        .await
        .map_err(|_| McpError::internal_error("query worker failed", None))?;

        let is_success = matches!(response, Response::Verified { .. });
        let mut body = serde_json::to_value(&response)
            .map_err(|_| McpError::internal_error("response serialization failed", None))?;
        let diagnostics = self.build_query_diagnostics(&meta, &stats, budget);
        body.as_object_mut()
            .expect("response serializes as JSON object")
            .insert("diagnostics".into(), diagnostics);
        Ok(finish_with_budget(body, is_success, budget))
    }

    async fn run_inspect_provenance(
        &self,
        arguments: Option<JsonObject>,
    ) -> Result<CallToolResponse, McpError> {
        let params: InspectProvenanceParams = parse_params(arguments, false)?;
        let budget = self.resolve_budget(params.max_bytes)?;
        let permit = self.acquire_permit().await?;
        let options = Arc::clone(&self.options);
        let response = tokio::task::spawn_blocking(move || {
            let _permit = permit;
            provenance_with_limit(
                &options.root,
                options.session.db(),
                params.symbol.as_deref(),
                options.large_workspace,
            )
        })
        .await
        .map_err(|_| McpError::internal_error("provenance worker failed", None))?;

        let is_success = matches!(response, ProvenanceResponse::Provenance(..));
        let mut body = serde_json::to_value(&response)
            .map_err(|_| McpError::internal_error("response serialization failed", None))?;
        if let Some(obj) = body.as_object_mut() {
            let files_read = obj.remove("files_read");
            let mut diag = json!({
                "max_bytes": budget,
                "payload_bytes": 0,
            });
            if let Some(count) = files_read {
                diag.as_object_mut()
                    .expect("diagnostics object")
                    .insert("files_read".into(), count);
            }
            obj.insert("diagnostics".into(), diag);
        }
        Ok(finish_with_budget(body, is_success, budget))
    }

    async fn run_minimal(
        &self,
        arguments: Option<JsonObject>,
    ) -> Result<CallToolResponse, McpError> {
        let params: MinimalParams = parse_params(arguments, false)?;
        let budget = self.options.max_bytes;
        let op = params.op.unwrap_or_default();
        if params.e && !matches!(op, MinimalOp::F) {
            return Err(McpError::invalid_params("e is only valid with op=f", None));
        }
        match op {
            MinimalOp::F => {
                let Some(symbol) = params.q else {
                    return Err(McpError::invalid_params("missing q", None));
                };
                let plan = self
                    .options
                    .session
                    .plan(&Request::InspectFact { symbol: &symbol });
                let writer = self.writer_permit(plan.selected()).await?;
                let permit = self.acquire_permit().await?;
                let options = Arc::clone(&self.options);
                let sym_clone = symbol.clone();
                let (response, _, _) = tokio::task::spawn_blocking(move || {
                    let _permits = (permit, writer);
                    options
                        .session
                        .execute_plan(Request::InspectFact { symbol: &sym_clone }, plan)
                })
                .await
                .map_err(|_| McpError::internal_error("query worker failed", None))?;
                match response {
                    Response::Verified {
                        symbol,
                        value,
                        evidence,
                        ..
                    } => {
                        let digests: Vec<(String, String)> = evidence
                            .iter()
                            .map(|e| (e.location.relative_path.clone(), e.location.digest.clone()))
                            .collect();
                        let compact_handle = self.options.evidence_mode != EvidenceMode::Full;
                        let ref_id = self
                            .refs
                            .lock()
                            .map_err(|_| McpError::internal_error("ref store unavailable", None))?
                            .insert(
                                self.options.root.clone(),
                                symbol,
                                value.clone(),
                                digests,
                                compact_handle,
                            )?;
                        let payload = if params.e {
                            let ev_val = format_evidence(&evidence, self.options.evidence_mode);
                            json!({"status": "verified", "value": value, "ref": ref_id, "evidence": ev_val})
                        } else {
                            json!({"status": "verified", "value": value, "ref": ref_id})
                        };
                        Ok(finish_text_only(payload, true, budget))
                    }
                    Response::Restricted { path, reason } => Ok(finish_text_only(
                        json!({"status": "restricted", "path": path, "reason": reason}),
                        false,
                        budget,
                    )),
                    Response::Unknown { reason } => Ok(finish_text_only(
                        json!({"status": "unknown", "reason": reason}),
                        false,
                        budget,
                    )),
                    _ => Ok(finish_text_only(
                        json!({"status": "unknown", "reason": "unexpected response"}),
                        false,
                        budget,
                    )),
                }
            }
            MinimalOp::E | MinimalOp::A => {
                let audit = matches!(op, MinimalOp::A);
                let Some(ref_id) = params.q else {
                    return Err(McpError::invalid_params("missing q", None));
                };
                let bound = self
                    .refs
                    .lock()
                    .map_err(|_| McpError::internal_error("ref store unavailable", None))?
                    .get(&ref_id, &self.options.root);
                let Some(RefEntry {
                    workspace: _,
                    symbol,
                    value: expected_value,
                    digests: expected_digests,
                }) = bound
                else {
                    return Ok(finish_text_only(
                        json!({"status": "unknown", "reason": "unknown or expired ref"}),
                        false,
                        budget,
                    ));
                };
                let plan = self
                    .options
                    .session
                    .plan(&Request::InspectFact { symbol: &symbol });
                let writer = self.writer_permit(plan.selected()).await?;
                let permit = self.acquire_permit().await?;
                let options = Arc::clone(&self.options);
                let sym_clone = symbol.clone();
                let (response, _, _) = tokio::task::spawn_blocking(move || {
                    let _permits = (permit, writer);
                    options
                        .session
                        .execute_plan(Request::InspectFact { symbol: &sym_clone }, plan)
                })
                .await
                .map_err(|_| McpError::internal_error("query worker failed", None))?;
                match response {
                    Response::Verified {
                        symbol,
                        scope,
                        value,
                        evidence,
                    } => {
                        let live_digests: Vec<(String, String)> = evidence
                            .iter()
                            .map(|e| (e.location.relative_path.clone(), e.location.digest.clone()))
                            .collect();
                        if value != expected_value || live_digests != expected_digests {
                            if let Ok(mut store) = self.refs.lock() {
                                store.remove(&ref_id);
                            }
                            return Ok(finish_text_only(
                                json!({"status": "unknown", "reason": "stale ref invalidated by source change"}),
                                false,
                                budget,
                            ));
                        }
                        let payload = if audit {
                            json!({
                                "status": "audit",
                                "ref": ref_id,
                                "symbol": symbol,
                                "scope": scope,
                                "value": value,
                                "evidence": evidence
                            })
                        } else {
                            let ev_val = format_evidence(&evidence, self.options.evidence_mode);
                            json!({"status": "evidence", "ref": ref_id, "value": value, "evidence": ev_val})
                        };
                        Ok(finish_text_only(payload, true, budget))
                    }
                    _ => {
                        if let Ok(mut store) = self.refs.lock() {
                            store.remove(&ref_id);
                        }
                        Ok(finish_text_only(
                            json!({"status": "unknown", "reason": "stale ref invalidated by source change"}),
                            false,
                            budget,
                        ))
                    }
                }
            }
            MinimalOp::S => {
                let Some(query) = params.q else {
                    return Err(McpError::invalid_params("missing q", None));
                };
                let plan = self.options.session.plan(&Request::FindSource {
                    query: &query,
                    depth: params.d,
                });
                let writer = self.writer_permit(plan.selected()).await?;
                let permit = self.acquire_permit().await?;
                let options = Arc::clone(&self.options);
                let (response, _, _) = tokio::task::spawn_blocking(move || {
                    let _permits = (permit, writer);
                    options.session.execute_plan(
                        Request::FindSource {
                            query: &query,
                            depth: params.d,
                        },
                        plan,
                    )
                })
                .await
                .map_err(|_| McpError::internal_error("query worker failed", None))?;
                let is_success = matches!(response, Response::Source { .. });
                let body = serde_json::to_value(&response)
                    .map_err(|_| McpError::internal_error("response serialization failed", None))?;
                Ok(finish_text_only(body, is_success, budget))
            }
            MinimalOp::P => {
                let permit = self.acquire_permit().await?;
                let options = Arc::clone(&self.options);
                let sym = params.q;
                let response = tokio::task::spawn_blocking(move || {
                    let _permit = permit;
                    provenance_with_limit(
                        &options.root,
                        options.session.db(),
                        sym.as_deref(),
                        options.large_workspace,
                    )
                })
                .await
                .map_err(|_| McpError::internal_error("provenance worker failed", None))?;
                let is_success = matches!(response, ProvenanceResponse::Provenance(..));
                let body = serde_json::to_value(&response)
                    .map_err(|_| McpError::internal_error("response serialization failed", None))?;
                Ok(finish_text_only(body, is_success, budget))
            }
        }
    }
}

impl ServerHandler for KiveMcpServer {
    fn get_info(&self) -> ServerConfig {
        if self.options.minimal {
            return ServerConfig::new(ServerCapabilities::builder().enable_tools().build())
                .with_server_info(Implementation::new("kive-mcp", env!("CARGO_PKG_VERSION")))
                .with_instructions(
                    "Read-only Python static integer verifier. Target code is never executed.",
                );
        }
        let mode = match self.options.session.requested() {
            kive_core::Strategy::Auto => "auto (optional SQLite)",
            kive_core::Strategy::Persistent => "persistent",
            kive_core::Strategy::Fresh => "fresh",
            kive_core::Strategy::Memory => "memory (L1 cache)",
            kive_core::Strategy::Tiered => "tiered (L1 + selective SQLite)",
        };
        ServerConfig::new(ServerCapabilities::builder().enable_tools().build())
            .with_server_info(
                Implementation::new("kive-mcp", env!("CARGO_PKG_VERSION"))
                    .with_title("KIVE MCP Server"),
            )
            .with_instructions(format!(
                "Read-only KIVE interface ({mode} mode, max_bytes={}). Target Python source is never executed. \
                 Workspace selection is operator-controlled. Verified facts cover bounded UTF-8 Python static constants \
                 and conservative selective symbol verification only; unsupported, missing, cyclic, ambiguous or unprovable queries return status=unknown \
                 without a value. Inspect provenance returns cache/edge diagnostics without exposing cached values.",
                self.options.max_bytes
            ))
    }

    async fn list_tools(
        &self,
        request: Option<PaginatedRequestParams>,
        _context: RequestContext<RoleServer>,
    ) -> Result<ListToolsResult, McpError> {
        reject_cursor(request.as_ref())?;
        Ok(ListToolsResult::with_all_items(self.tools.as_ref().clone()))
    }

    fn get_tool(&self, name: &str) -> Option<Tool> {
        self.tools.iter().find(|t| t.name == name).cloned()
    }

    async fn call_tool(
        &self,
        request: CallToolRequestParams,
        _context: RequestContext<RoleServer>,
    ) -> Result<CallToolResponse, McpError> {
        if self.options.root.canonicalize().ok().as_ref() != Some(&self.options.root) {
            return Err(McpError::internal_error("workspace root changed", None));
        }
        let call = async {
            if self.options.minimal {
                return match request.name.as_ref() {
                    TOOL_MINIMAL_KIVE => self.run_minimal(request.arguments).await,
                    _ => Err(McpError::new(
                        McpError::method_not_found::<CallToolRequestMethod>().code,
                        "unknown tool",
                        None,
                    )),
                };
            }
            match request.name.as_ref() {
                TOOL_FIND_SOURCE => self.run_find_source(request.arguments).await,
                TOOL_INSPECT_FACT => self.run_inspect_fact(request.arguments).await,
                TOOL_INSPECT_PROVENANCE => self.run_inspect_provenance(request.arguments).await,
                _ => Err(McpError::new(
                    McpError::method_not_found::<CallToolRequestMethod>().code,
                    "unknown tool",
                    None,
                )),
            }
        };
        tokio::select! {
            biased;
            _ = _context.ct.cancelled() => Err(McpError::new(
                rmcp::model::ErrorCode(-32800),
                "request cancelled",
                None,
            )),
            result = call => result,
        }
    }
}

fn parse_params<T>(arguments: Option<JsonObject>, required: bool) -> Result<T, McpError>
where
    T: serde::de::DeserializeOwned,
{
    let object = match arguments {
        Some(obj) => Value::Object(obj),
        None if required => {
            return Err(McpError::invalid_params("missing tool arguments", None));
        }
        None => Value::Object(JsonObject::new()),
    };
    serde_json::from_value(object)
        .map_err(|_| McpError::invalid_params("invalid tool arguments", None))
}

fn serialized_len(value: &Value) -> usize {
    serde_json::to_vec(value)
        .expect("serializable JSON value")
        .len()
}

fn update_payload_bytes(body: &mut Value) -> usize {
    let mut estimate = serialized_len(body);
    for _ in 0..5 {
        if let Some(diag) = body.get_mut("diagnostics").and_then(Value::as_object_mut) {
            diag.insert("payload_bytes".into(), json!(estimate));
        } else {
            return estimate;
        }
        let actual = serialized_len(body);
        if actual == estimate {
            return actual;
        }
        estimate = actual;
    }
    serialized_len(body)
}

fn finish_text_only(body: Value, is_success: bool, budget: usize) -> CallToolResponse {
    let encoded = serde_json::to_string(&body).expect("serializable JSON value");
    if encoded.len() <= budget {
        let content = vec![ContentBlock::text(encoded)];
        return if is_success {
            CallToolResult::success(content).into()
        } else {
            CallToolResult::error(content).into()
        };
    }
    let err = serde_json::to_string(&json!({
        "status": "unknown",
        "reason": format!("insufficient budget: need {} bytes", encoded.len()),
    }))
    .expect("serializable JSON error");
    CallToolResult::error(vec![ContentBlock::text(err)]).into()
}

fn format_evidence(evidence: &[kive_core::Excerpt], mode: EvidenceMode) -> Value {
    match mode {
        EvidenceMode::Full => serde_json::to_value(evidence).expect("serializable evidence"),
        EvidenceMode::Compact => Value::Array(
            evidence
                .iter()
                .map(|e| json!([e.location.relative_path, e.location.line]))
                .collect(),
        ),
        EvidenceMode::CompactSource => Value::Array(
            evidence
                .iter()
                .map(|e| json!([e.location.relative_path, e.location.line, e.source]))
                .collect(),
        ),
    }
}

fn build_minimal_tool(evidence_mode: EvidenceMode) -> Tool {
    let desc = match evidence_mode {
        EvidenceMode::Full => {
            "Read-only Python verifier. op: f=fact(default, e=true inline evidence), s=source(d=0..8), e=evidence(ref), a=audit(ref), p=provenance."
        }
        EvidenceMode::Compact => {
            "Read-only Python verifier. op: f=fact(default, e=true inline [path,line]), s=source(d=0..8), e=evidence(ref), a=full audit(ref), p=provenance."
        }
        EvidenceMode::CompactSource => {
            "Read-only Python verifier. op: f=fact(default, e=true inline [path,line,src]), s=source(d=0..8), e=evidence(ref), a=full audit(ref), p=provenance."
        }
    };
    Tool::new(
        TOOL_MINIMAL_KIVE,
        desc,
        schema_for_input::<MinimalParams>().expect("valid minimal input schema"),
    )
    .with_annotations(read_only_annotations("KIVE"))
}

fn finish_with_budget(mut body: Value, is_success: bool, budget: usize) -> CallToolResponse {
    let actual = update_payload_bytes(&mut body);
    if actual <= budget {
        let result = if is_success {
            CallToolResult::structured(body)
        } else {
            CallToolResult::structured_error(body)
        };
        return result.into();
    }

    let reason = format!("insufficient budget: need {actual} bytes");
    let mut error_with_diag = json!({
        "status": "unknown",
        "reason": reason,
        "diagnostics": {
            "max_bytes": budget,
            "payload_bytes": 0,
        },
    });
    if update_payload_bytes(&mut error_with_diag) <= budget {
        return CallToolResult::structured_error(error_with_diag).into();
    }

    let minimal = json!({
        "status": "unknown",
        "reason": format!("insufficient budget: need {actual} bytes"),
    });
    if serialized_len(&minimal) <= budget {
        return CallToolResult::structured_error(minimal).into();
    }

    CallToolResult::structured_error(json!({
        "status": "unknown",
        "reason": format!("insufficient budget: error response exceeds {budget} bytes (need {actual} bytes)"),
    }))
    .into()
}

fn read_only_annotations(title: &str) -> ToolAnnotations {
    ToolAnnotations::with_title(title)
        .read_only(true)
        .destructive(false)
        .idempotent(true)
        .open_world(false)
}

fn raw_object_schema(value: Value) -> Arc<JsonObject> {
    let map = value
        .as_object()
        .expect("output schema must be a JSON object")
        .clone();
    Arc::new(map)
}

fn excerpt_schema() -> Value {
    json!({
        "type": "object",
        "required": [
            "symbol", "role", "relative_path", "line", "end_line",
            "start_byte", "end_byte", "digest", "source"
        ],
        "properties": {
            "symbol": { "type": "string" },
            "role": { "type": "string" },
            "relative_path": { "type": "string" },
            "line": { "type": "integer", "minimum": 1 },
            "end_line": { "type": "integer", "minimum": 1 },
            "start_byte": { "type": "integer", "minimum": 0 },
            "end_byte": { "type": "integer", "minimum": 0 },
            "digest": { "type": "string" },
            "source": { "type": "string" }
        },
        "additionalProperties": false
    })
}

fn diagnostics_schema(include_stats: bool) -> Value {
    let mut props = json!({
        "mode": { "type": "string", "enum": ["fresh", "persistent"] },
        "verifier_version": { "type": "string" },
        "branch": { "type": ["string", "null"] },
        "max_bytes": { "type": "integer", "minimum": 1 },
        "payload_bytes": { "type": "integer", "minimum": 0 },
        "files_read": { "type": "integer", "minimum": 0 }
    });
    if include_stats {
        props.as_object_mut().expect("object").insert(
            "stats".into(),
            json!({
                "type": "object",
                "required": [
                    "files_read", "parses", "reused_facts", "evaluated_facts",
                    "arithmetic", "retries", "changed_modules"
                ],
                "properties": {
                    "files_read": { "type": "integer", "minimum": 0 },
                    "parses": { "type": "integer", "minimum": 0 },
                    "reused_facts": { "type": "integer", "minimum": 0 },
                    "evaluated_facts": { "type": "integer", "minimum": 0 },
                    "arithmetic": { "type": "integer", "minimum": 0 },
                    "execution": {
                        "type": "object",
                        "required": [
                            "requested", "selected", "scope", "reason", "fallback",
                            "observations", "selection_ns", "update_ns",
                            "estimated_variable_ns", "engine_ns"
                        ],
                        "properties": {
                            "requested": { "enum": ["auto", "persistent", "fresh", "memory", "tiered"] },
                            "selected": { "enum": ["persistent", "fresh", "memory", "tiered"] },
                            "scope": { "enum": ["full", "scoped"] },
                            "reason": { "type": "string" },
                            "fallback": { "type": ["string", "null"] },
                            "observations": { "type": "integer", "minimum": 0 },
                            "selection_ns": { "type": "integer", "minimum": 0 },
                            "update_ns": { "type": "integer", "minimum": 0 },
                            "estimated_variable_ns": { "type": ["integer", "null"], "minimum": 0 },
                            "engine_ns": { "type": "integer", "minimum": 0 }
                        },
                        "additionalProperties": false
                    },
                    "io": {
                        "type": "object",
                        "required": [
                            "scoped", "opens", "source_bytes", "control_reads", "control_bytes",
                            "metadata", "scans", "entries", "hashes", "hashed_bytes",
                            "validation_reads", "validation_bytes", "lookups", "hits", "misses",
                            "sql_selects", "sql_row_changes", "invalidated", "revalidated",
                            "binding_visits", "discovery_visits"
                        ],
                        "properties": {
                            "scoped": { "type": "boolean" },
                            "opens": { "type": "integer", "minimum": 0 },
                            "source_bytes": { "type": "integer", "minimum": 0 },
                            "control_reads": { "type": "integer", "minimum": 0 },
                            "control_bytes": { "type": "integer", "minimum": 0 },
                            "metadata": { "type": "integer", "minimum": 0 },
                            "scans": { "type": "integer", "minimum": 0 },
                            "entries": { "type": "integer", "minimum": 0 },
                            "hashes": { "type": "integer", "minimum": 0 },
                            "hashed_bytes": { "type": "integer", "minimum": 0 },
                            "validation_reads": { "type": "integer", "minimum": 0 },
                            "validation_bytes": { "type": "integer", "minimum": 0 },
                            "lookups": { "type": "integer", "minimum": 0 },
                            "hits": { "type": "integer", "minimum": 0 },
                            "misses": { "type": "integer", "minimum": 0 },
                            "sql_selects": { "type": "integer", "minimum": 0 },
                            "sql_row_changes": { "type": "integer", "minimum": 0 },
                            "invalidated": { "type": "integer", "minimum": 0 },
                            "revalidated": { "type": "integer", "minimum": 0 },
                            "binding_visits": { "type": "integer", "minimum": 0 },
                            "discovery_visits": { "type": "integer", "minimum": 0 }
                        },
                        "additionalProperties": false
                    },
                    "retries": { "type": "integer", "minimum": 0 },
                    "changed_modules": { "type": "array", "items": { "type": "string" } }
                },
                "additionalProperties": false
            }),
        );
    }
    json!({
        "type": "object",
        "required": ["max_bytes", "payload_bytes"],
        "properties": props,
        "additionalProperties": false
    })
}

fn restricted_branch_schema(include_stats: bool) -> Value {
    json!({
        "type": "object",
        "required": ["status", "path", "reason"],
        "properties": {
            "status": { "const": "restricted" },
            "path": { "type": "string" },
            "reason": { "type": "string" },
            "diagnostics": diagnostics_schema(include_stats)
        },
        "additionalProperties": false
    })
}

fn unknown_branch_schema(include_stats: bool) -> Value {
    json!({
        "type": "object",
        "required": ["status", "reason"],
        "properties": {
            "status": { "const": "unknown" },
            "reason": { "type": "string" },
            "diagnostics": diagnostics_schema(include_stats)
        },
        "additionalProperties": false
    })
}

fn build_find_source_tool(compact: bool, metrics: bool) -> Tool {
    let include_stats = !compact || metrics;
    let output_schema = json!({
        "type": "object",
        "required": ["status"],
        "oneOf": [
            {
                "type": "object",
                "required": ["status", "excerpts", "omitted", "diagnostics"],
                "properties": {
                    "status": { "const": "source" },
                    "excerpts": { "type": "array", "items": excerpt_schema() },
                    "omitted": { "type": "array", "items": { "type": "string" } },
                    "diagnostics": diagnostics_schema(include_stats)
                },
                "additionalProperties": false
            },
            {
                "type": "object",
                "required": ["status", "candidates", "diagnostics"],
                "properties": {
                    "status": { "const": "ambiguous" },
                    "candidates": { "type": "array", "items": { "type": "string" } },
                    "diagnostics": diagnostics_schema(include_stats)
                },
                "additionalProperties": false
            },
            restricted_branch_schema(include_stats),
            unknown_branch_schema(include_stats)
        ]
    });
    let desc = if compact {
        "Read-only exact Python source excerpts and call hints within max_bytes. Never executes target code."
    } else {
        "Retrieve exact Python declaration excerpts and optional direct-call hints within a byte budget. Read-only with respect to target source; updates the private SQLite cache only when configured without --fresh. Never executes target code."
    };
    Tool::new(
        TOOL_FIND_SOURCE,
        desc,
        schema_for_input::<FindSourceParams>().expect("valid find_source input schema"),
    )
    .with_title("Find Python Source")
    .with_raw_output_schema(raw_object_schema(output_schema))
    .with_annotations(read_only_annotations("Find Python Source"))
}

fn build_inspect_fact_tool(compact: bool, metrics: bool) -> Tool {
    let include_stats = !compact || metrics;
    let output_schema = json!({
        "type": "object",
        "required": ["status"],
        "oneOf": [
            {
                "type": "object",
                "required": ["status", "symbol", "scope", "value", "evidence", "diagnostics"],
                "properties": {
                    "status": { "const": "verified" },
                    "symbol": { "type": "string" },
                    "scope": { "type": "string" },
                    "value": {
                        "anyOf": [
                            { "type": "integer" },
                            { "type": "boolean" },
                            { "type": "string" },
                            {
                                "type": "object",
                                "required": ["type", "items"],
                                "properties": {
                                    "type": { "const": "tuple" },
                                    "items": { "type": "array" }
                                },
                                "additionalProperties": false
                            }
                        ]
                    },
                    "evidence": { "type": "array", "items": excerpt_schema() },
                    "diagnostics": diagnostics_schema(include_stats)
                },
                "additionalProperties": false
            },
            restricted_branch_schema(include_stats),
            unknown_branch_schema(include_stats)
        ]
    });
    let desc = if compact {
        "Verify module.NAME static constant declaration from current bytes with evidence, or status=unknown. Read-only on target source."
    } else {
        "Verify a module.NAME static constant declaration from current source bytes, returning the verified typed value with complete source provenance and refresh diagnostics, or status=unknown without a value. Read-only with respect to target source; updates the private SQLite cache only when configured without --fresh."
    };
    Tool::new(
        TOOL_INSPECT_FACT,
        desc,
        schema_for_input::<InspectFactParams>().expect("valid inspect_fact input schema"),
    )
    .with_title("Inspect Verified Fact")
    .with_raw_output_schema(raw_object_schema(output_schema))
    .with_annotations(read_only_annotations("Inspect Verified Fact"))
}

fn build_inspect_provenance_tool(compact: bool) -> Tool {
    let symbol_schema = json!({
        "type": ["object", "null"],
        "required": [
            "symbol", "candidate_state", "unverified_candidate_only", "signature",
            "module_digest_status", "affected_by_changes", "direct_inputs",
            "direct_dependents", "transitive_dependents", "note"
        ],
        "properties": {
            "symbol": { "type": "string" },
            "candidate_state": { "type": "string" },
            "unverified_candidate_only": { "type": "boolean" },
            "signature": { "type": ["string", "null"] },
            "module_digest_status": { "type": "string" },
            "affected_by_changes": { "type": ["boolean", "null"] },
            "direct_inputs": { "type": "array", "items": { "type": "string" } },
            "direct_dependents": { "type": "array", "items": { "type": "string" } },
            "transitive_dependents": { "type": "array", "items": { "type": "string" } },
            "note": { "type": "string" }
        },
        "additionalProperties": false
    });
    let output_schema = json!({
        "type": "object",
        "required": ["status"],
        "oneOf": [
            {
                "type": "object",
                "required": [
                    "status", "mode", "verifier_version", "branch", "cache_state",
                    "cache_error", "workspace_modules", "conflicting_modules",
                    "stored_modules", "added_modules", "modified_modules",
                    "deleted_modules", "changed_modules", "stored_fact_count",
                    "dirty_fact_count", "edge_count", "symbol_provenance", "diagnostics"
                ],
                "properties": {
                    "status": { "const": "provenance" },
                    "mode": { "type": "string", "enum": ["fresh", "persistent"] },
                    "verifier_version": { "type": "string" },
                    "branch": { "type": ["string", "null"] },
                    "cache_state": { "type": "string" },
                    "cache_error": { "type": ["string", "null"] },
                    "workspace_modules": { "type": "array", "items": { "type": "string" } },
                    "conflicting_modules": { "type": "array", "items": { "type": "string" } },
                    "stored_modules": { "type": "array", "items": { "type": "string" } },
                    "added_modules": { "type": "array", "items": { "type": "string" } },
                    "modified_modules": { "type": "array", "items": { "type": "string" } },
                    "deleted_modules": { "type": "array", "items": { "type": "string" } },
                    "changed_modules": { "type": "array", "items": { "type": "string" } },
                    "stored_fact_count": { "type": "integer", "minimum": 0 },
                    "dirty_fact_count": { "type": "integer", "minimum": 0 },
                    "edge_count": { "type": "integer", "minimum": 0 },
                    "symbol_provenance": symbol_schema,
                    "diagnostics": diagnostics_schema(false)
                },
                "additionalProperties": false
            },
            unknown_branch_schema(false)
        ]
    });
    let desc = if compact {
        "Read-only cache state, module diffs and dependency edges without exposing cached values."
    } else {
        "Inspect read-only cache state, verifier policy, refresh diagnostics (added, modified, deleted modules), and stored dependency edges without modifying SQLite or exposing cached integer values."
    };
    Tool::new(
        TOOL_INSPECT_PROVENANCE,
        desc,
        schema_for_input::<InspectProvenanceParams>()
            .expect("valid inspect_provenance input schema"),
    )
    .with_title("Inspect Knowledge Provenance")
    .with_raw_output_schema(raw_object_schema(output_schema))
    .with_annotations(read_only_annotations("Inspect Knowledge Provenance"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn prefix_preserves_high_bits_and_sequence_fails_closed() {
        assert_eq!(session_id(u128::MAX).len(), 22);
        assert_ne!(session_id(0), session_id(62u128.pow(8)));
        let mut refs = EvidenceRefs::new();
        let insert = |refs: &mut EvidenceRefs| {
            refs.insert(
                PathBuf::from("ws"),
                "a.X".into(),
                kive_core::FactValue::Int(1),
                vec![],
                true,
            )
        };
        refs.next_seq = u64::MAX;
        assert!(insert(&mut refs).is_err());
        refs.next_seq = 0;
        refs.session_prefix.clear();
        assert!(insert(&mut refs).is_err());
        assert!(refs.entries.is_empty());
    }

    #[test]
    fn independent_sessions_do_not_alias_evidence_references() {
        let ws_a = PathBuf::from("/workspace-a");
        let ws_b = PathBuf::from("/workspace-b");
        let mut first = EvidenceRefs::new();
        let old = first
            .insert(
                ws_a.clone(),
                "session.TTL_SECONDS".into(),
                kive_core::FactValue::Int(1800),
                vec![],
                false,
            )
            .unwrap();
        let old_compact = first
            .insert(
                ws_a.clone(),
                "session.TTL_SECONDS".into(),
                kive_core::FactValue::Int(1800),
                vec![],
                true,
            )
            .unwrap();
        assert_eq!(old_compact.len(), 24); // 22 base62 + '-' + '1'
        let mut second = EvidenceRefs::new();
        let new = second
            .insert(
                ws_a.clone(),
                "settings.MINUTES".into(),
                kive_core::FactValue::Int(30),
                vec![],
                true,
            )
            .unwrap();
        // Cross-session and cross-workspace isolation
        assert!(second.get(&old, &ws_a).is_none());
        assert!(second.get(&old_compact, &ws_a).is_none());
        assert!(second.get(&new, &ws_b).is_none());
        assert_eq!(
            second.get(&new, &ws_a).unwrap().value,
            kive_core::FactValue::Int(30)
        );
        // FIFO eviction invalidates old handle permanently
        for _ in 0..MAX_EVIDENCE_REFS {
            second
                .insert(
                    ws_a.clone(),
                    "settings.MINUTES".into(),
                    kive_core::FactValue::Int(30),
                    vec![],
                    true,
                )
                .unwrap();
        }
        assert!(second.get(&new, &ws_a).is_none());
    }
}
