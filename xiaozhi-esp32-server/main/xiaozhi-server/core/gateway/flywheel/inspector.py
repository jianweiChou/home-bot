"""AI flywheel inspector: strict InspectionResult schema, guardrails, and optimization history."""
import json
import os
import tempfile
import threading
import time
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path

from core import paths
from core.gateway import conversations
from core.gateway.flywheel import metrics, rollback, rules

_DEFAULT_PATH = Path("data") / "flywheel" / "optimizations.jsonl"
OPT_PATH = _DEFAULT_PATH
_lock = threading.Lock()

ALLOWED_KINDS = {
    "add_hotword",
    "remove_hotword",
    "add_correction",
    "remove_correction",
    "update_call_names",
    "add_filler",
    "update_prompt",
    "code_suggestion",
}
BUS_HOTWORD_KINDS = {"add_hotword", "add_correction"}


class InspectorError(Exception):
    pass


def _path() -> Path:
    return OPT_PATH if OPT_PATH != _DEFAULT_PATH else paths.data_path("flywheel", "optimizations.jsonl")


def _read_all() -> list[dict]:
    p = _path()
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return out


def _write_all(items: list[dict]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".optimizations.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for item in items:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
        os.replace(tmp, p)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def validate_inspection_result(raw: dict) -> dict:
    """Validate and normalize strict InspectionResult JSON schema."""
    if not isinstance(raw, dict):
        raise InspectorError("巡检结果必须是 JSON 对象")
    summary = str(raw.get("summary") or "").strip() or "完成对话巡检"
    actions_in = raw.get("actions")
    if not isinstance(actions_in, list):
        raise InspectorError("巡检结果缺少 actions 列表")

    normalized = []
    for idx, act in enumerate(actions_in):
        if not isinstance(act, dict):
            continue
        kind = str(act.get("kind") or "").strip()
        if kind not in ALLOWED_KINDS:
            continue
        scope = "external" if kind == "code_suggestion" else str(act.get("scope") or "bus").strip()
        if scope not in ("bus", "external"):
            scope = "bus"
        try:
            conf = max(0.0, min(1.0, float(act.get("confidence", 0.7))))
        except (TypeError, ValueError):
            conf = 0.7
        ev = act.get("evidence_ids")
        evidence_ids = [str(x) for x in ev] if isinstance(ev, list) else []
        normalized.append({
            "id": str(act.get("id") or f"act_{idx + 1:02d}"),
            "kind": kind,
            "scope": scope,
            "target_agent": str(act.get("target_agent") or "all").strip(),
            "before": act.get("before"),
            "after": act.get("after"),
            "reason": str(act.get("reason") or "").strip(),
            "confidence": round(conf, 2),
            "evidence_ids": evidence_ids,
        })
    return {"summary": summary, "actions": normalized}


def _heuristic_analyze(items: list[dict], target_agent: str) -> dict:
    """Deterministic fallback analyzer producing strict InspectionResult JSON."""
    actions: list[dict] = []
    correction_pairs: Counter[tuple[str, str]] = Counter()
    evidence_by_pair: dict[tuple[str, str], list[str]] = {}
    slow_external: list[dict] = []

    for it in items:
        raw = str(it.get("raw") or "").strip()
        text = str(it.get("text") or "").strip()
        tags = it.get("auto_tags") or []
        if raw and text and raw != text and ("retry" in tags or "asr_suspect" in tags):
            pair = (raw, text)
            correction_pairs[pair] += 1
            evidence_by_pair.setdefault(pair, []).append(it["id"])
        tel = it.get("telemetry") or {}
        tot = it.get("total_ms") or 0
        if it.get("agent") and it.get("agent") != "upstream" and (
            (tel.get("route") == "L2_LLM" and tot >= 1500) or tot >= 2500
        ):
            slow_external.append(it)

    for (wrong, right), cnt in correction_pairs.most_common(3):
        actions.append({
            "id": f"act_{len(actions) + 1:02d}",
            "kind": "add_correction",
            "scope": "bus",
            "target_agent": target_agent,
            "before": None,
            "after": {"from": wrong, "to": right},
            "reason": f"发现 {cnt} 次相似 ASR 误识别并伴随异常标签",
            "confidence": 0.9 if cnt >= 2 else 0.78,
            "evidence_ids": evidence_by_pair[(wrong, right)][:5],
        })

    if slow_external:
        sample = slow_external[0]
        actions.append({
            "id": f"act_{len(actions) + 1:02d}",
            "kind": "code_suggestion",
            "scope": "external",
            "target_agent": sample.get("agent") or target_agent,
            "before": f"共 {len(slow_external)} 条请求耗时偏高（示例 {sample.get('total_ms')}ms）",
            "after": f"建议在 {sample.get('agent')} 中为高频问法「{sample.get('text', '')[:20]}」补充快路径/缓存规则",
            "reason": "外部智能体响应耗时偏高，建议优化其内部快路径",
            "confidence": 0.82,
            "evidence_ids": [x["id"] for x in slow_external[:5]],
        })

    anom_count = sum(1 for x in items if x.get("auto_tags") or (x.get("feedback") or {}).get("rating") == "down")
    summary = (
        f"扫描 {len(items)} 条对话（异常/差评 {anom_count} 条），产出 {len(actions)} 条结构化建议。"
        if actions
        else f"扫描 {len(items)} 条对话（异常/差评 {anom_count} 条），暂无需调整的高置信度问题。"
    )
    return {"summary": summary, "actions": actions}


def _resolve_inspector_llm(config: dict, rule_cfg: dict) -> dict | None:
    from core.gateway import models_store

    model_id = str(rule_cfg.get("inspector_model_id") or "").strip()
    if model_id == "heuristic":
        return None
    if model_id and model_id != "selected":
        found = models_store.resolve_model(config, model_id)
        if found:
            return {"base_url": found["base_url"], "model": found["model_name"], "api_key": found["api_key"]}

    mode = rule_cfg.get("inspector_llm_mode") or "selected"
    if mode == "heuristic":
        return None
    if mode == "custom":
        base_url = str(rule_cfg.get("inspector_base_url") or "").strip().rstrip("/")
        model = str(rule_cfg.get("inspector_model") or "").strip()
        api_key = str(rule_cfg.get("inspector_api_key") or "").strip()
        if base_url and model and api_key:
            return {"base_url": base_url, "model": model, "api_key": api_key}
        return None
    found = models_store.resolve_model(config, "selected")
    if found:
        return {"base_url": found["base_url"], "model": found["model_name"], "api_key": found["api_key"]}
    return None


def _extract_json_obj(text: str) -> dict | None:
    raw = str(text or "").strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if len(lines) >= 3:
            raw = "\n".join(lines[1:-1]).strip()
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            try:
                obj = json.loads(raw[start:end + 1])
                return obj if isinstance(obj, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def _call_llm_inspector(config: dict, items: list[dict], agent: str, rule_cfg: dict, transport=None) -> dict | None:
    import httpx

    llm = _resolve_inspector_llm(config, rule_cfg)
    if not llm:
        return None

    compact = []
    for it in items[:40]:
        compact.append({
            "id": it.get("id"),
            "agent": it.get("agent"),
            "raw": it.get("raw"),
            "text": it.get("text"),
            "reply": (it.get("reply") or "")[:120],
            "status": it.get("status"),
            "total_ms": it.get("total_ms"),
            "telemetry": it.get("telemetry"),
            "auto_tags": it.get("auto_tags"),
            "feedback": (it.get("feedback") or {}).get("rating"),
            "feedback_note": (it.get("feedback") or {}).get("note"),
        })

    system_prompt = (
        "你是家庭语音网关的 AI 巡检器。请分析对话日志（重点关注带 auto_tags 异常、feedback='down' 差评或高耗时记录），"
        "严格输出一个 JSON 对象，格式为：\n"
        '{"summary": "一句话总结", "actions": [{"id": "act_01", "kind": "add_hotword|add_correction|update_prompt|code_suggestion", '
        '"scope": "bus|external", "target_agent": "xmark或对应agent", "before": null或原值, '
        '"after": "热词字符串 或 {\\"from\\":\\"错词\\",\\"to\\":\\"正词\\"} 或 建议文本", '
        '"reason": "原因", "confidence": 0.0到1.0, "evidence_ids": ["conv_id"]}]}\n'
        "规则：ASR听错用 add_correction(scope=bus) 或 add_hotword(scope=bus)；外部服务慢或漏匹配用 code_suggestion(scope=external)；"
        "如果没有高置信度可优化项，返回 actions: []。只输出纯 JSON，不要任何多余文字。"
    )
    body = {
        "model": llm["model"],
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps({"agent": agent, "records": compact}, ensure_ascii=False)},
        ],
        "temperature": 0.2,
    }
    headers = {"Authorization": f"Bearer {llm['api_key']}", "Content-Type": "application/json"}
    with httpx.Client(timeout=25.0, trust_env=False, transport=transport) as client:
        resp = client.post(f"{llm['base_url']}/chat/completions", json=body, headers=headers)
        resp.raise_for_status()
        data = resp.json()
    content = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
    return _extract_json_obj(content)


def run_inspection(config: dict, agent: str = "all", trigger: str = "manual", llm_fn=None) -> dict:
    """Run an inspection pass, enforce guardrails, optionally auto-apply hotwords, and save record."""
    r = rules.get_rules()
    res = conversations.query(agent=agent, limit=100, offset=0)
    items = [x for x in res["items"] if x.get("layer") not in ("wake", "filter")]

    raw_result = None
    if items:
        try:
            if llm_fn is not None:
                raw_result = llm_fn(items, agent)
            else:
                raw_result = _call_llm_inspector(config, items, agent, r)
        except Exception:  # noqa: BLE001
            raw_result = None

    parsed = validate_inspection_result(raw_result) if raw_result else _heuristic_analyze(items, agent)

    auto_eligible = []
    pending_only = []
    for act in parsed["actions"]:
        if (
            r["auto_apply_hotwords"]
            and act["scope"] == "bus"
            and act["kind"] in BUS_HOTWORD_KINDS
            and act["confidence"] >= 0.85
        ):
            auto_eligible.append(act)
        else:
            pending_only.append(act)

    snapshot = None
    status = "pending" if parsed["actions"] else "dismissed"
    applied_at = None

    if auto_eligible and not pending_only:
        snapshot = rollback.capture_snapshot()
        rollback.apply_bus_actions(auto_eligible, max_hotwords=r["max_hotwords_per_run"])
        status = "auto_applied"
        applied_at = time.time()
    elif auto_eligible and pending_only:
        # Apply eligible hotwords immediately if budget > 0, keep whole card pending for remaining actions
        snapshot = rollback.capture_snapshot()
        rollback.apply_bus_actions(auto_eligible, max_hotwords=r["max_hotwords_per_run"])
        applied_at = time.time()

    evidence_quotes = []
    ev_ids = {eid for a in parsed["actions"] for eid in a.get("evidence_ids", [])}
    for it in items:
        if it["id"] in ev_ids:
            evidence_quotes.append({
                "id": it["id"],
                "text": it.get("text", ""),
                "raw": it.get("raw", ""),
                "tags": it.get("auto_tags", []),
            })

    now = time.time()
    opt = {
        "id": f"opt_{datetime.fromtimestamp(now).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}",
        "ts": now,
        "agent": agent or "all",
        "trigger": trigger,
        "analyzed_count": len(items),
        "summary": parsed["summary"],
        "actions": parsed["actions"],
        "evidence": evidence_quotes[:10],
        "snapshot": snapshot,
        "status": status,
        "applied_at": applied_at,
    }

    with _lock:
        all_opts = _read_all()
        all_opts.append(opt)
        _write_all(all_opts)
    return opt


def list_optimizations(agent: str = "all", limit: int = 30) -> list[dict]:
    with _lock:
        opts = _read_all()
    if agent and agent != "all":
        opts = [o for o in opts if o.get("agent") in (agent, "all")]
    opts.reverse()
    out = []
    for o in opts[:max(1, min(limit, 100))]:
        item = {k: v for k, v in o.items() if k != "snapshot"}
        item["has_snapshot"] = bool(o.get("snapshot"))
        if o.get("applied_at"):
            item["compare"] = metrics.compare_window(o["applied_at"], agent=o.get("agent", "all"))
        out.append(item)
    return out


def _mutate_opt(opt_id: str, fn) -> dict:
    with _lock:
        opts = _read_all()
        target = None
        for idx, o in enumerate(opts):
            if o.get("id") == opt_id:
                target = fn(dict(o))
                opts[idx] = target
                break
        if target is None:
            raise InspectorError("没有找到这条优化记录")
        _write_all(opts)
        return target


def apply_optimization(opt_id: str) -> dict:
    r = rules.get_rules()

    def _do(opt: dict) -> dict:
        if opt.get("status") not in ("pending",):
            raise InspectorError("该记录当前状态不可应用")
        bus_actions = [a for a in opt.get("actions", []) if a.get("scope") == "bus"]
        if bus_actions:
            if not opt.get("snapshot"):
                opt["snapshot"] = rollback.capture_snapshot()
            rollback.apply_bus_actions(bus_actions, max_hotwords=r["max_hotwords_per_run"])
        opt["status"] = "applied"
        opt["applied_at"] = time.time()
        return opt

    return _mutate_opt(opt_id, _do)


def dismiss_optimization(opt_id: str) -> dict:
    def _do(opt: dict) -> dict:
        if opt.get("status") != "pending":
            raise InspectorError("只能忽略待确认的记录")
        opt["status"] = "dismissed"
        return opt

    return _mutate_opt(opt_id, _do)


def rollback_optimization(opt_id: str) -> dict:
    def _do(opt: dict) -> dict:
        if opt.get("status") not in ("applied", "auto_applied"):
            raise InspectorError("只有已应用的记录才能回滚")
        if not opt.get("snapshot"):
            raise InspectorError("没有保存配置快照，无法回滚")
        rollback.restore_snapshot(opt["snapshot"])
        opt["status"] = "rolled_back"
        opt["rolled_back_at"] = time.time()
        return opt

    return _mutate_opt(opt_id, _do)


def check_auto_rollback() -> list[str]:
    """Auto-rollback recent `auto_applied` optimizations if anomaly rate spikes beyond rule threshold."""
    r = rules.get_rules()
    threshold = float(r.get("auto_rollback_error_increase_pct", 10.0))
    rolled = []
    for opt in list_optimizations(limit=20):
        if opt.get("status") != "auto_applied" or not opt.get("has_snapshot"):
            continue
        cmp = opt.get("compare") or {}
        if (cmp.get("after_count") or 0) < 5 or cmp.get("before_error_rate") is None or cmp.get("after_error_rate") is None:
            continue
        if cmp["after_error_rate"] - cmp["before_error_rate"] >= threshold:
            rollback_optimization(opt["id"])
            rolled.append(opt["id"])
    return rolled
