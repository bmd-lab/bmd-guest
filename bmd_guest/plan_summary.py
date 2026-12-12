"""Bounded, verbatim projections of a BMD Compute plan response.

A full plan can exceed the runtime's tool-result budget, and silent truncation
loses whatever comes last. `summarize` returns a deterministic projection that
always fits the budget; `section` returns one top-level section verbatim so
that nothing omitted from the summary is out of reach.

Both only select and copy. No value is rewritten, rounded, defaulted, ranked
or interpreted; no scientific rule lives here (BMD Compute owns them all).
Absent fields are reported as absent, never filled in. Pure functions: no
I/O, no transport, no state.
"""

import json

SUMMARY_SCHEMA = "bmd_guest.plan_summary"
SUMMARY_VERSION = 1
STATEMENT = ("Projection of BMD Compute's plan response. Every value is copied unchanged from Compute; "
             "a treatment's rule_id is copied from the method consideration with the same id. "
             "Sections marked projected or omitted are incomplete here, not absent from the plan. "
             "A plan runs, validates and permits nothing.")
READ_MORE = ('To read one section verbatim, repeat compute_plan with the same arguments plus '
             '"section": "<name>". The plan is not requested again.')

# Paths a current plan carries (checked against Compute f428ed0). Missing ones
# are listed under "absent" so an older service degrades visibly.
EXPECTED = (
    ("plan_digest",), ("plan_digest_version",), ("request", "desired_output"), ("workflow", "stages"),
    ("automatic_treatments", "applied_treatments"), ("method_considerations", "considerations"),
    ("resources",), ("resource_selection",), ("policies",),
)
# Keys whose values are codes or diagnostics wherever they occur in a plan.
CODE_KEYS = frozenset({
    "code", "diagnostic_code", "diagnostics", "diagnostic", "warnings", "warning",
    "rejection", "rejections", "refusal", "refusals", "problem", "error", "errors",
})
MAX_SCAN_NODES = 200000
MAX_CODE_VALUE_CHARS = 600

_TOP = ("api_version", "schema", "schema_version", "plan_digest", "plan_digest_version",
        "capability_schema_version", "request", "resources", "policies")
_STAGE = ("index", "stage_type", "theory", "modifiers")
_APPLIED = ("consideration_id", "rule_id", "modifier", "display_name", "application_state", "stage_indices",
            "source")
_CONSIDERATION = ("id", "method", "modifier", "status", "selection_state", "automatic_application_state",
                  "automatic_stage_indices", "trigger_classes", "trigger_elements")
_POLICY_SOURCE = ("rule_id", "policy_id", "policy_version", "dft_u_policy_id", "dft_u_policy_version")
_TREATMENT_HEAD = ("mode", "source", "desired_output", "advisory_consideration_ids")
_DFT_U = ("consideration_id", "decision", "gate", "gate_reason", "deciding_anion", "elements")


def size(value):
    """Characters the value occupies in a tool result."""
    return len(json.dumps(value, ensure_ascii=False, default=str))


def _pick(value, keys):
    if type(value) is not dict:
        return value
    return {key: value[key] for key in keys if key in value}


def _pick_all(items, keys):
    if type(items) is not list:
        return items
    return [_pick(item, keys) for item in items]


def _get(document, path):
    for key in path:
        if type(document) is not dict or key not in document:
            return None, False
        document = document[key]
    return document, True


def codes(body):
    """Every code/diagnostic value in the plan, with its JSON path, copied verbatim."""
    found, stack, seen = [], [("", body)], 0
    while stack:
        path, value = stack.pop()
        seen += 1
        if seen > MAX_SCAN_NODES:
            found.append({"path": "", "value": "code_scan_incomplete"})
            break
        if type(value) is dict:
            for key in sorted(value, reverse=True):
                child, child_path = value[key], (path + "." + key) if path else key
                if key in CODE_KEYS and child not in (None, [], {}, ""):
                    if size(child) <= MAX_CODE_VALUE_CHARS:
                        found.append({"path": child_path, "value": child})
                    else:
                        found.append({"path": child_path, "chars": size(child)})
                stack.append((child_path, child))
        elif type(value) is list:
            for index in range(len(value) - 1, -1, -1):
                stack.append(("%s[%d]" % (path, index), value[index]))
    return found


def _rule_ids(considerations):
    rules = {}
    if type(considerations) is list:
        for item in considerations:
            if type(item) is dict and type(item.get("policy_source")) is dict and "rule_id" in item["policy_source"]:
                rules.setdefault(item.get("id"), item["policy_source"]["rule_id"])
    return rules


def _applied(treatments, rules):
    result = []
    for item in treatments if type(treatments) is list else []:
        if type(item) is dict and "rule_id" not in item and item.get("consideration_id") in rules:
            item = dict(item, rule_id=rules[item["consideration_id"]])
        result.append(_pick(item, _APPLIED))
    return result


def _considerations(block):
    if type(block) is not dict:
        return block
    projected = _pick(block, ("policy_version",))
    items = block.get("considerations")
    if type(items) is list:
        projected["considerations"] = [
            dict(_pick(item, _CONSIDERATION), policy_source=_pick(item["policy_source"], _POLICY_SOURCE))
            if type(item) is dict and type(item.get("policy_source")) is dict else _pick(item, _CONSIDERATION)
            for item in items]
    return projected


def _resource_selection(block, keep_stages):
    if type(block) is not dict:
        return block
    return {key: ({k: v for k, v in value.items() if keep_stages or k != "stages"} if type(value) is dict else value)
            for key, value in block.items()}


def _treatments(block, rules, detail):
    if type(block) is not dict:
        return block
    projected = _pick(block, _TREATMENT_HEAD)
    if "applied_treatments" in block:
        projected["applied_treatments"] = _applied(block["applied_treatments"], rules)
    if "omitted_treatments" in block:
        omitted = block["omitted_treatments"]
        projected["omitted_treatments"] = (
            [{k: v for k, v in item.items() if detail or k != "omitted_stages"} if type(item) is dict else item
             for item in omitted] if type(omitted) is list else omitted)
    if detail:
        if "not_applicable_considerations" in block:
            projected["not_applicable_considerations"] = block["not_applicable_considerations"]
        if type(block.get("dft_u")) is dict:
            projected["dft_u"] = _pick(block["dft_u"], _DFT_U)
    return projected


def _projection(body, level):
    """Level 0 keeps descriptive detail (per-stage walltimes, omitted-stage labels,
    DFT+U decision, structure, software); 1 drops the detail; 2 also drops structure
    and software. Each dropped part stays readable as a section."""
    considerations, _ = _get(body, ("method_considerations", "considerations"))
    rules = _rule_ids(considerations)
    plan = _pick(body, _TOP)
    workflow = body.get("workflow")
    if type(workflow) is dict:
        plan["workflow"] = dict(_pick(workflow, ("recipe", "stage_count")),
                                **({"stages": _pick_all(workflow["stages"], _STAGE)} if "stages" in workflow else {}))
    if "automatic_treatments" in body:
        plan["automatic_treatments"] = _treatments(body["automatic_treatments"], rules, level == 0)
    if "method_considerations" in body:
        plan["method_considerations"] = _considerations(body["method_considerations"])
    if "resource_selection" in body:
        plan["resource_selection"] = _resource_selection(body["resource_selection"], level == 0)
    if level < 2:
        for key in ("structure", "software"):
            if key in body:
                plan[key] = body[key]
    return plan


def _sections(body, plan):
    listing = []
    for name in sorted(body):
        if name not in plan:
            state = "omitted"
        elif plan[name] == body[name]:
            state = "verbatim"
        else:
            state = "projected"
        listing.append({"section": name, "chars": size(body[name]), "in_summary": state})
    return listing


def _absent(body):
    """Expected paths whose key is missing. A null that Compute states (for
    example no method considerations for Si) is a value, not an absence."""
    missing = []
    for path in EXPECTED:
        document = body
        for key in path:
            if document is None:
                break
            if type(document) is not dict or key not in document:
                missing.append(".".join(path))
                break
            document = document[key]
    return missing


def _header(level):
    return {"schema": SUMMARY_SCHEMA, "version": SUMMARY_VERSION, "level": level,
            "statement": STATEMENT, "read_more": READ_MORE}


def _plan_summary(reply, body, budget):
    found = codes(body)
    absent = _absent(body)
    for level in (0, 1, 2):
        plan = _projection(body, level)
        result = {"ok": True, "status": reply.get("status"), "summary": _header(level), "plan": plan,
                  "codes": found, "absent": absent, "sections": _sections(body, plan)}
        if size(result) <= budget:
            return result
    # Last resort, still copy-only: digest, codes and the section index, bounded.
    digest = body.get("plan_digest") if size(body.get("plan_digest")) <= 200 else "omitted_for_budget"
    result = {"ok": True, "status": reply.get("status"), "summary": _header(3),
              "plan": {"plan_digest": digest}, "codes": [], "absent": absent[:16],
              "sections": [{"section": name[:64], "chars": size(body[name])} for name in sorted(body)[:64]]}
    for item in found:
        if size(result) + size(item) + 2 > budget - 200:
            result["codes_omitted_for_budget"] = len(found) - len(result["codes"])
            break
        result["codes"].append(item)
    if size(result) > budget:
        result["sections"] = "omitted_for_budget: %d sections" % len(body)
    if size(result) > budget:
        result = {"ok": True, "status": reply.get("status"), "error": "plan_summary_exceeds_result_budget",
                  "plan_digest": digest}
    return result


def summarize(reply, budget):
    """A bounded projection of one gate reply to a plan request. The result
    never exceeds `budget` characters for any budget of at least 500."""
    if type(reply) is not dict or reply.get("ok") is not True:
        return reply if size(reply) <= budget else {"ok": False, "error": "gate_reply_exceeds_result_budget"}
    body = reply.get("body")
    if type(body) is not dict:
        if size(reply) <= budget:
            return reply
        return {"ok": True, "status": reply.get("status"), "error": "plan_response_exceeds_result_budget",
                "chars": size(body)}
    if "plan_digest" not in body and "error" in body:
        # Compute's own rejection (e.g. 422 with a diagnostic code): small, passed through whole.
        whole = {"ok": True, "status": reply.get("status"), "body": body}
        if size(whole) <= budget:
            return whole
    return _plan_summary(reply, body, budget)


def section(reply, name, budget):
    """One top-level section of the plan response, verbatim, with its digest."""
    if type(reply) is not dict or reply.get("ok") is not True or type(reply.get("body")) is not dict:
        return summarize(reply, budget)
    body = reply["body"]
    if name not in body:
        return {"ok": False, "error": "plan_section_unavailable", "status": reply.get("status"),
                "available_sections": sorted(body)}
    result = {"ok": True, "status": reply.get("status"), "plan_digest": body.get("plan_digest"),
              "plan_digest_version": body.get("plan_digest_version"), "section": name, "value": body[name]}
    if size(result) <= budget:
        return result
    value = body[name]
    return {"ok": False, "error": "plan_section_exceeds_result_budget", "section": name, "chars": size(value),
            "budget": budget, "plan_digest": body.get("plan_digest"),
            "subsection_chars": ({key: size(item) for key, item in sorted(value.items())[:64]}
                                 if type(value) is dict else None)}
