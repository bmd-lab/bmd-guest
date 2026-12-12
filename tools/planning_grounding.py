"""Check that a planning answer cites only what its tool results contain.

Development and acceptance tool, not part of the runtime: it decides nothing
for the model and is never deployed. The offline tests use it on scripted
answers; for live acceptance, pipe a planning-channel reply (its "advice" and
"tool_trace") into it:

    ssh <planning participant> ask < request.json | python3 tools/planning_grounding.py

It reports every plan digest, rule id, code-like identifier, INCAR-style
setting and walltime in the answer that does not appear in a tool result the
model received, and any sentence that claims something was run, prepared,
submitted, validated, approved or permitted. It is a tripwire for review, not
proof of correctness: prose can still be wrong without tripping it.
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
NEGATION = re.compile(r"\b(?:not|nothing|no|never|none|neither)\b|n't\b", re.I)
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


def main(stdin=sys.stdin, stdout=sys.stdout):
    reply = json.load(stdin)
    answer = (reply.get("advice") or {}).get("text", "")
    result = findings(answer, tool_texts_from_trace(reply.get("tool_trace", [])))
    stdout.write(json.dumps({"findings": result}, indent=2) + "\n")
    return 1 if result else 0


if __name__ == "__main__":
    sys.exit(main())
