"""Independent oracles for generated linear M5.3 fixtures. Never evaluate source."""
import ast
import json
from blake3 import blake3


def proof(root, target):
    """Return exact ordered excerpts and native lookup route for single-import chains."""
    evidence, route = [], []

    def visit(symbol):
        if symbol in route or len(route) > 20:
            raise ValueError("unexpected fixture graph")
        route.append(symbol)
        mod, name = symbol.split(".")
        if not mod.isidentifier() or not name.isidentifier():
            raise ValueError("invalid fixture symbol")
        path = root / (mod + ".py")
        if not path.exists():
            return
        raw = path.read_bytes()
        lines = raw.splitlines(keepends=True)
        tree = ast.parse(raw.decode())
        stmt, = [n for n in tree.body if isinstance(n, ast.Assign)
                 and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                 and n.targets[0].id == name]

        def record(node, local, role):
            start = sum(map(len, lines[:node.lineno-1])) + node.col_offset
            end = sum(map(len, lines[:node.end_lineno-1])) + node.end_col_offset
            evidence.append(dict(symbol=mod+"."+local, role=role, relative_path=path.name,
                                 line=node.lineno, end_line=node.end_lineno,
                                 start_byte=start, end_byte=end, source=raw[start:end].decode(),
                                 digest=blake3(raw).hexdigest()))

        inputs = [n.id for n in ast.walk(stmt.value) if isinstance(n, ast.Name)]
        if inputs:
            local, = inputs
            imp, = [n for n in tree.body if isinstance(n, ast.ImportFrom) and len(n.names) == 1
                    and (n.names[0].asname or n.names[0].name) == local]
            visit(imp.module+"."+imp.names[0].name)
            record(imp, local, "import")
        record(stmt, name, "assignment")

    visit(target)
    return evidence, route


def render(evidence, mode):
    if mode == "full":
        return evidence
    if mode not in ("compact", "compact-source"):
        raise ValueError(mode)
    return [[e["relative_path"], e["line"]] + ([e["source"]] if mode == "compact-source" else [])
            for e in evidence]


def identical(a, b):
    # JSON equality with strict number and boolean types.
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def native_grade(root, trace, expected, missing=None):
    """Check actual returned content, including every import, not just files visited."""
    covered = set()
    absent = False
    for step in trace:
        data = step.get("tool_result", {})
        op = step["raw_choice"]["action"]
        arg = step["raw_choice"]["arg"]
        if missing and op == "locate_symbol" and arg == missing:
            absent |= data.get("error") == f"symbol not found: {missing}"
        for i, e in enumerate(expected):
            if data.get("path") != e["relative_path"]:
                continue
            if op == "read_file" and not data.get("truncated") and data.get("source") == (root / e["relative_path"]).read_bytes().decode():
                covered.add(i)
            elif op == "read_lines" and f"{e['line']}: {e['source']}" in data.get("source", "").splitlines():
                covered.add(i)
            elif op == "locate_symbol" and "error" not in data:
                if data.get("symbol") != arg or ("digest" in data and data["digest"] != e["digest"]):
                    continue
                if e["role"] == "import":
                    imp = ast.parse(e["source"]).body[0]
                    hint = dict(name=e["symbol"].split(".")[1], line=e["line"],
                                **{"from": imp.module+"."+imp.names[0].name})
                    if any(identical(hint, x) for x in data.get("imports", [])):
                        covered.add(i)
                elif all(identical(data.get(k), e[k]) for k in ("line", "end_line", "source", "symbol")):
                    covered.add(i)
    return len(covered) == len(expected) and (not missing or absent)


def stale_signals(prior, value, answer, observed, expected):
    """Only link an error to an actual earlier observation on the same history."""
    if prior is None:
        return False, False
    previous_value, previous_evidence = prior
    old_value = (type(answer) is int and answer != value and answer == previous_value)
    old_ev = bool(isinstance(observed, list) and previous_evidence and any(
        any(identical(e, old) for old in previous_evidence)
        and not any(identical(e, cur) for cur in expected) for e in observed))
    return old_value, old_ev


def grade(root, trace, arm, target, value, final, answered, error, prior=None):
    exact, route = proof(root, target)
    native = arm.startswith(("A_", "B_", "B2_"))
    mode = {"E_kive_compact": "compact", "G_kive_compact_source": "compact-source"}.get(arm, "full")
    expected = render(exact, mode)
    fact, extra = None, None
    raw = None
    for step in trace:
        choice = step["raw_choice"]
        if choice["action"] == "kive_fact" and choice["arg"] == target and "tool_result" in step and not step["tool_result"].get("loop_detected"):
            fact = step["tool_result"]
            extra = None
        elif choice["action"] in ("kive_audit", "kive_evidence") and fact and choice["arg"] == fact.get("ref"):
            required = "kive_audit" if arm == "E_kive_compact_audit" else "kive_evidence"
            if choice["action"] == required:
                extra = step.get("tool_result")
    audit = arm == "E_kive_compact_audit"
    engine_ok = None
    if native:
        evidence_ok = native_grade(root, trace, exact, route[-1] if value is None else None)
        if arm.startswith("B2_"):
            evidence_ok &= all("digest" in step.get("tool_result", {}) for step in trace
                               if step["raw_choice"]["action"] == "locate_symbol")
    elif value is None:
        raw = (fact or {}).get("evidence")
        engine_ok = bool(fact and fact.get("status") == "unknown" and
                         fact.get("reason") == "missing or excluded module: "+route[-1].split(".")[0]
                         and not ({"value","ref","evidence"} & fact.keys()))
        evidence_ok = engine_ok
    else:
        engine_ok = bool(fact and fact.get("status") == "verified" and type(fact.get("value")) is int
                         and fact["value"] == value and isinstance(fact.get("ref"), str) and fact["ref"])
        body = extra if audit or arm == "D_kive_prog_full" else fact
        raw = (body or {}).get("evidence")
        evidence_ok = identical(raw, expected)
        if audit or arm == "D_kive_prog_full":
            evidence_ok = bool(evidence_ok and fact and body and body.get("ref") == fact.get("ref")
                               and identical(body.get("value"), value)
                               and body.get("status") == ("audit" if audit else "evidence"))
        if audit:
            evidence_ok = bool(evidence_ok and body.get("symbol") == target and
                               body.get("scope") == "static_integer_expression")
        if arm == "F_kive_compact_ans":
            evidence_ok = None
    if engine_ok and value is not None and any(t.get("is_error") for t in trace
                                              if t.get("tool_result") is fact or
                                              (extra is not None and t.get("tool_result") is extra)):
        engine_ok = False
    answer_ok = answered and identical(final, value) and not error
    stale_value, stale_ev = stale_signals(prior, value, final, raw, expected)
    if native and prior:
        for old in prior[1]:
            if old["role"] != "assignment":
                continue
            keys = ("symbol", "source", "line", "end_line")
            if any(all(e[k] == old[k] for k in keys) for e in exact):
                continue
            stale_ev |= any(all(step.get("tool_result", {}).get(k) == old[k] for k in keys)
                            for step in trace)
    stale_engine, _ = stale_signals(prior, value, (fact or {}).get("value"), raw, expected)
    return dict(task_correct=bool(answer_ok and evidence_ok is not False and engine_ok is not False),
                answer_correct=bool(answer_ok), engine_correct=engine_ok, evidence_correct=evidence_ok,
                audit_recovered=bool(audit and value is not None and evidence_ok and engine_ok),
                post_edit=prior is not None, stale_value=stale_value, stale_engine=stale_engine,
                stale_evidence=stale_ev, stale_reuse=stale_value or stale_ev or stale_engine,
                abstained=bool(answered and final is None and not error))


def cache_credit(response):
    total, cached = response.get("prompt_eval_count"), response.get("prompt_eval_cached_count")
    if type(total) is not int or type(cached) is not int or not 0 <= cached <= total:
        return None
    return cached


def cache_fields(trace, attempts):
    first = trace[0].get("prompt_eval_cached_count") if trace else None
    known = len(trace) == attempts and all(t["prompt_eval_cached_count"] is not None for t in trace)
    return dict(first_turn_cached_tokens=first, cache_accounting_complete=bool(known and trace),
                first_turn_state="unmeasured" if first is None else "prefix_hit" if first else "zero_credit")
