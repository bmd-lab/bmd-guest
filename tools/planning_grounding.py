"""Check that a planning answer cites only what its tool results contain.

Development and acceptance tool, not part of the runtime: it decides nothing
for the model and is never deployed. The offline tests use it on scripted
answers; for live acceptance, pipe a planning-channel reply (its "advice" and
"tool_trace") into it:

    ssh <planning participant> ask < request.json | python3 tools/planning_grounding.py

It reports every plan digest, rule id, code-like identifier, INCAR-style
setting and walltime in the answer that does not appear in a tool result the
model received, and any sentence that claims something was run, prepared,
submitted, validated, approved or permitted. Separately ("scope"), it reports
sentences that claim more than a plan computes: unqualified ground-state
claims, omitted physics described as an estimate, claims that outputs can be
converted into another quantity, and a plan requested after saying no Desired
Output provides the goal. It is a tripwire for review, not proof of
correctness: prose can still be wrong without tripping it.
"""

import json
import re
import sys

DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
WALLTIME = re.compile(r"(?<![0-9:])[0-9]{1,4}:[0-5][0-9]:[0-5][0-9](?![0-9:])")
# Dotted identifiers with an underscore (rule ids such as dftu.mp_oxide_fluoride,
# policy ids such as bmd_compute.dft_u); ordinary prose ("e.g.") never matches.
DOTTED = re.compile(r"(?<![\w.])[a-z][a-z0-9_]*\.[a-z][a-z0-9_.]*[a-z0-9](?![\w])")
# snake_case identifiers: codes, states, desired outputs, modifiers.
SNAKE = re.compile(r"(?<![\w.])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?!\w|\.\w)")
SETTING = re.compile(r"\b([A-Z][A-Z0-9_]{2,})\b\s*(?:=|:|of|is)?\s*(-?[0-9]+(?:\.[0-9]+)?)\b")
CLAIM = re.compile(r"\b(?:was|were|has been|have been|is being|got|already)\s+"
                   r"(?:run|executed|submitted|prepared|validated|approved|permitted|completed|started)\b", re.I)
NEGATION = re.compile(r"\b(?:not|nothing|no|never|none|neither|cannot)\b|n't\b", re.I)
TOOL_RESULT_PREFIX = "Tool result for "


def tool_texts_from_trace(trace, include_requests=True):
    """The tool results the model received, from a planning reply's tool_trace,
    then (optionally) the Compute requests it made: it may repeat what it asked for."""
    texts = [event["content"] for event in trace
             if event.get("event") == "tool_result_received_by_model" and type(event.get("content")) is str]
    if include_requests:
        texts += [json.dumps(event["request"], ensure_ascii=False) for event in trace
                  if event.get("event") == "compute_call" and event.get("request") is not None]
    return texts


def tool_texts_from_messages(messages):
    return [m["content"] for m in messages
            if m.get("role") == "user" and m.get("content", "").startswith(TOOL_RESULT_PREFIX)]


def _leaves(value, out):
    if type(value) is dict:
        for key, item in value.items():
            if type(item) in (int, float) and type(item) is not bool:
                out.setdefault(key, set()).add(float(item))
            elif type(item) is list and item and all(type(x) in (int, float) and type(x) is not bool for x in item):
                out.setdefault(key, set()).update(float(x) for x in item)
            _leaves(item, out)
    elif type(value) is list:
        for item in value:
            _leaves(item, out)
    return out


def _numeric_settings(texts):
    settings = {}
    for text in texts:
        body = text.split("\n", 1)[1] if text.startswith(TOOL_RESULT_PREFIX) and "\n" in text else text
        try:
            _leaves(json.loads(body), settings)
        except ValueError:
            continue
    return settings


def findings(answer, tool_texts):
    """Ungrounded items and run/permission claims in `answer`; empty when clean."""
    corpus = "\n".join(tool_texts)
    settings = _numeric_settings(tool_texts)
    found = []
    for kind, pattern in (("digest", DIGEST), ("walltime", WALLTIME), ("identifier", DOTTED), ("identifier", SNAKE)):
        for match in pattern.finditer(answer):
            if match.group(0) not in corpus:
                found.append({"kind": kind, "value": match.group(0)})
    for match in SETTING.finditer(answer):
        key, number = match.group(1), float(match.group(2))
        if key in settings and number not in settings[key]:
            found.append({"kind": "setting", "value": match.group(0)})
        elif key not in settings and '"%s"' % key not in corpus:
            found.append({"kind": "setting", "value": match.group(0)})
    for match in CLAIM.finditer(answer):
        if not NEGATION.search(answer[max(0, match.start() - 30):match.start()]):
            found.append({"kind": "claim", "value": match.group(0)})
    return found


# Scope tripwires: statements that go beyond what a plan computes. They name no
# material, method or element; each matches a pattern of reasoning, not a case.
SENTENCE = re.compile(r"[^.!?\n]+(?:[.!?]|$)", re.M)
GROUND_STATE = re.compile(r"\bground[- ]state\b|\blowest[- ]energy (?:structure|configuration|state)\b", re.I)
# Words that make a ground-state sentence a limitation or a condition, not a claim.
QUALIFIED = re.compile(r"\b(?:not|no|cannot|only|whether|unless|if|whereas|rather than|instead)\b|n't\b", re.I)
SOFTENED = re.compile(r"\b(?:qualitative|rough|approximate|approximat\w+|estimat\w+|indicative)\b", re.I)
DERIVATION = re.compile(r"\b(?:can|could|may|might)\s+(?:then\s+)?be\s+(?:used|post-?processed)\s+to\s+"
                        r"(?:calculate|compute|derive|extract|obtain|determine|get)\b"
                        r"|\b(?:to|can|could)\s+(?:extract|derive)\b", re.I)
NO_OUTPUT = re.compile(r"\b(?:does not|doesn't|do not|cannot)\s+(?:have|provide|offer|produce)\s+an?\s+"
                       r"(?:specific\s+|direct\s+|dedicated\s+|separate\s+)?[^.\n]{0,40}?(?:desired\s+)?output\b"
                       r"|\bno\s+(?:available\s+|specific\s+|direct\s+)?desired\s+output\s+(?:provides|produces|gives)\b",
                       re.I)
UNSUPPORTED_PHYSICS = ("omitted_unsupported_combination", "unsupported_for_workflow")


def _sentences(text):
    return [s.strip() for s in SENTENCE.findall(text) if s.strip()]


def plan_requested(trace):
    return any(event.get("event") == "compute_call" and event.get("operation") == "plan" for event in trace)


def scope_findings(answer, tool_texts, plan_was_requested):
    """Sentences that claim more than a plan computes; empty when none.

    ground_state_claim: an unqualified ground-state claim (a plan computes the
    supplied structure in its starting configuration). softened_omission: an
    answer that calls a result an estimate or approximation while a tool result
    says physics was omitted as unsupported. derivation_claim: a claim that
    outputs can be turned into another quantity. substitute_plan: the answer
    says no Desired Output provides the goal, yet a plan was requested.
    A tripwire for review: a flagged sentence may be justified, and an
    unflagged answer can still overreach."""
    corpus = "\n".join(tool_texts)
    omitted = any(marker in corpus for marker in UNSUPPORTED_PHYSICS)
    found = []
    for sentence in _sentences(answer):
        if GROUND_STATE.search(sentence) and not QUALIFIED.search(sentence):
            found.append({"kind": "ground_state_claim", "value": sentence})
        if omitted and SOFTENED.search(sentence) and not NEGATION.search(sentence):
            found.append({"kind": "softened_omission", "value": sentence})
        for match in DERIVATION.finditer(sentence):
            if not NEGATION.search(sentence[:match.start()]):
                found.append({"kind": "derivation_claim", "value": sentence})
                break
        if plan_was_requested and NO_OUTPUT.search(sentence):
            found.append({"kind": "substitute_plan", "value": sentence})
    return found


def main(stdin=sys.stdin, stdout=sys.stdout):
    reply = json.load(stdin)
    answer = (reply.get("advice") or {}).get("text", "")
    trace = reply.get("tool_trace", [])
    result = findings(answer, tool_texts_from_trace(trace))
    scope = scope_findings(answer, tool_texts_from_trace(trace, include_requests=False), plan_requested(trace))
    stdout.write(json.dumps({"findings": result, "scope": scope}, indent=2) + "\n")
    return 1 if result or scope else 0


if __name__ == "__main__":
    sys.exit(main())
