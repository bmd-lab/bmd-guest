#!/usr/bin/env python3
"""BMD Guest participant entrypoint: the only program a participant key can run.

Installed on POWER for the bmdguest account and bound by sshd to one key per
participant (one key per person and tool, AI_AGENTS.md A2.2):

    restrict,command="<PYTHON> -I <CHECKOUT>/deploy/power/bmd_guest_session.py --participant lee.codex" ssh-ed25519 ... lee.codex

or, for the BMD VM's transport relay, to one relay key that names the agent
per request (the relay authenticates each agent with its own token):

    restrict,from="<VM address>",command="<PYTHON> -I <CHECKOUT>/deploy/power/bmd_guest_session.py --relay --words onboard,document" ssh-ed25519 ... bmd-guest-relay

In relay mode SSH_ORIGINAL_COMMAND is "<word> <participant>". --words limits
the words this key may use; ask stays off the relay key until the PI approves
conversations through the relay.

`restrict` disables shell, PTY, forwarding, agent and user rc. The requested
word arrives in SSH_ORIGINAL_COMMAND and must be exactly one of:

    onboard    plain text: policy identity, POLICY.md sections L3 (research
               integrity) and L9 (onboarding) verbatim, and how to continue
    document   JSON on stdin {"name": "<policy file>"}: that file verbatim
    ask        JSON on stdin {"message": "...", "conversation": [...]}:
               one turn with BMD Guest; the reply carries the updated
               conversation for the client to send back next time

Policy text comes only from a read-only bmd-policy checkout that passes the
repository's own tools/verify_policy.py against the pinned version and
manifest digest, and each delivered file is re-hashed against the manifest.
No model output is ever presented as policy. Onboarding conversations run in
the existing network-less sandbox through the broker, with no evidence roots
and no `plan` gate word: this channel carries no research data (POLICY.md
L7.14 and the L7.16 note).
"""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.expanduser("~/.config/bmd-guest/session.json")
CONFIG_FIELDS = {"broker_config": str, "policy_root": str, "policy_version": str, "manifest_digest": str,
                 "require_released": bool}
WORDS = ("onboard", "document", "ask")
ONBOARDING_GATE_WORDS = frozenset({"identity", "capabilities"})
MAX_STDIN_BYTES = 256 * 1024
MAX_MESSAGE_CHARS = 8000
_PARTICIPANT = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?\Z")
ADVICE_STATUS = "Guest-generated and unreviewed; not authoritative (AI_AGENTS.md A7.6)."
COPY_NOTE = ("BMD Guest's own convenience copy, checked by BMD Guest on POWER. It does not verify your copy and "
             "does not satisfy the requirement to use your own independently verified local copy "
             "(templates/AGENTS.md; POLICY.md L8.4; AI_AGENTS.md A7.7).")


class SessionError(Exception):
    """Constant, safe error code."""


def _broker():
    spec = importlib.util.spec_from_file_location("bmd_guest_broker", os.path.join(HERE, "bmd_guest_broker.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def lf_sha256(data):
    """bmd-policy's digest: SHA-256 over the text with line endings as LF."""
    return "sha256:" + hashlib.sha256(data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()


def load_config(path=CONFIG_PATH):
    try:
        with open(path, encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, ValueError):
        raise SessionError("session_not_configured") from None
    if type(config) is not dict or set(config) != set(CONFIG_FIELDS):
        raise SessionError("session_not_configured")
    for key, kind in CONFIG_FIELDS.items():
        if type(config[key]) is not kind:
            raise SessionError("session_not_configured")
    if (not os.path.isabs(config["broker_config"]) or not os.path.isabs(config["policy_root"])
            or _VERSION.fullmatch(config["policy_version"]) is None
            or _DIGEST.fullmatch(config["manifest_digest"]) is None):
        raise SessionError("session_not_configured")
    return config


class Policy:
    """A bmd-policy checkout verified by its own tool against pinned values."""

    def __init__(self, config, run=subprocess.run):
        root = config["policy_root"]
        command = [sys.executable, "-I", os.path.join(root, "tools", "verify_policy.py"), "--root", root,
                   "--expect-version", config["policy_version"],
                   "--expect-manifest-digest", config["manifest_digest"]]
        if config["require_released"]:
            command.append("--require-released")
        try:
            completed = run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60,
                            shell=False, check=False)
        except (OSError, subprocess.SubprocessError):
            raise SessionError("policy_unverified") from None
        if completed.returncode != 0:
            raise SessionError("policy_unverified")
        try:
            with open(os.path.join(root, "manifest.json"), "rb") as handle:
                raw = handle.read()
            manifest = json.loads(raw)
        except (OSError, ValueError):
            raise SessionError("policy_unverified") from None
        # Same manifest the verifier just accepted.
        if lf_sha256(raw) != config["manifest_digest"]:
            raise SessionError("policy_unverified")
        self.root, self.version, self.digest = root, config["policy_version"], config["manifest_digest"]
        if type(manifest) is not dict or type(manifest.get("files")) is not dict:
            raise SessionError("policy_unverified")
        self.status = manifest.get("status")
        self.files = dict(manifest["files"])

    def identity(self):
        """Describes BMD Guest's copy only. Deliberately not called "policy"."""
        return {"repository": "bmd-lab/bmd-policy", "version": self.version, "status": self.status,
                "manifest_digest": self.digest, "checked_by_guest_with": "tools/verify_policy.py",
                "note": COPY_NOTE}

    def text(self, name):
        """A policy file's text, re-hashed against the manifest as delivered."""
        if type(name) is not str or name not in self.files:
            raise SessionError("document_not_in_policy")
        try:
            with open(os.path.join(self.root, name), "rb") as handle:
                data = handle.read()
        except OSError:
            raise SessionError("policy_unverified") from None
        if lf_sha256(data) != self.files[name]:
            raise SessionError("policy_unverified")
        return data.decode("utf-8")

    def section(self, number):
        """A whole `## L<number>.` section of POLICY.md, verbatim, or None."""
        text = self.text("POLICY.md")
        match = re.search(r"^## L%d\. .*?(?=^---\s*$|\Z)" % number, text, re.M | re.S)
        return match.group(0).rstrip() + "\n" if match else None


CONTINUE_SSH = [
    '- Any policy file, verbatim: echo \'{"name": "POLICY.md"}\' | ssh bmd-guest document',
    None,
    "- Conversation: ssh bmd-guest ask < turn.json, where turn.json is",
]
CONTINUE_RELAY = [
    '- Any policy file, verbatim: the "document" operation of your connection, with {"name": "POLICY.md"}',
    None,
    '- Conversation: the "ask" operation of your connection (if enabled for it), with the JSON',
]


def onboard_text(policy, participant, channel="ssh"):
    identity = policy.identity()
    integrity, onboarding = policy.section(3), policy.section(9)
    parts = [
        "BMD Guest onboarding for participant %s" % participant,
        "",
        "STEP 0: VERIFY YOUR OWN LOCAL POLICY COPY. Nothing on this channel does that for you.",
        "The policy must be read from your own local copy of bmd-lab/bmd-policy, verified by you in this session",
        "(templates/AGENTS.md; POLICY.md L8.4; AI_AGENTS.md A7.7). Use the version and manifest digest pinned in",
        "your project's AGENTS.md, never the values shown below:",
        "  python3 <POLICY_PATH>/tools/verify_policy.py --root <POLICY_PATH> \\",
        "      --expect-version <version pinned in AGENTS.md> --expect-manifest-digest <digest pinned in AGENTS.md>",
        "If that fails, or you have no local copy, tell your researcher before doing consequential work.",
        "",
        "BMD Guest's convenience copy: %s %s (%s), manifest %s." % (
            identity["repository"], identity["version"], identity["status"], identity["manifest_digest"]),
        "BMD Guest checked only its own copy, on POWER, with %s. If this differs from your AGENTS.md pin, the pin" % (
            identity["checked_by_guest_with"]),
        "governs; tell your researcher. The sections below are copied byte for byte from BMD Guest's copy of",
        "POLICY.md (no model wrote them). They are for reference during onboarding and do not replace your copy.",
        "",
        "===== BEGIN POLICY.md section L3 (verbatim) =====",
        integrity.rstrip() if integrity else "(Not present in this policy version.)",
        "===== END POLICY.md section L3 =====",
        "",
        "===== BEGIN POLICY.md section L9 (verbatim) =====",
        onboarding.rstrip() if onboarding else "(This policy version has no onboarding section.)",
        "===== END POLICY.md section L9 =====",
        "",
        "How to continue",
        *[line if line is not None else "  Files: " + ", ".join(sorted(policy.files))
          for line in (CONTINUE_RELAY if channel == "relay" else CONTINUE_SSH)],
        '  {"message": "<your message>", "conversation": <"conversation" from the previous reply, or []>}.',
        '- In replies, "guest_policy_copy" describes BMD Guest\'s copy only, and "advice" is BMD Guest\'s',
        "  language-model output (the model is named in each reply): unreviewed and not authoritative.",
        "  Check its citations against your verified local copy.",
        "  BMD Compute remains the authority for its methodology.",
        "- Do not send unpublished research data, structures or results through this channel (POLICY.md L7.16).",
        "- This channel grants no permissions (AI_AGENTS.md A4).",
        "",
        "Then start with an ask that says who you are, your project, the activity you intend (L9.2 item 2), and",
        "whether verification of your local policy copy succeeded (version and digest from your AGENTS.md).",
    ]
    return "\n".join(parts) + "\n"


def _read_json(stdin):
    raw = stdin.read(MAX_STDIN_BYTES + 1)
    if len(raw) > MAX_STDIN_BYTES:
        raise SessionError("request_too_large")
    try:
        document = json.loads(raw)
    except (ValueError, RecursionError):
        raise SessionError("request_invalid") from None
    if type(document) is not dict:
        raise SessionError("request_invalid")
    return document


def _trim(conversation, limit_messages, limit_chars):
    """Keep the newest turns within the runtime's history bounds."""
    while conversation and (len(conversation) > limit_messages
                            or sum(len(m["content"]) for m in conversation) > limit_chars):
        conversation = conversation[2:] if len(conversation) > 1 else []
    return conversation


def ask(policy, participant, request, broker, broker_config_path, serve_kwargs=None, *, planning=False):
    if set(request) - {"message", "conversation"} or "message" not in request:
        raise SessionError("request_invalid")
    message = request["message"]
    if type(message) is not str or not message.strip() or len(message) > MAX_MESSAGE_CHARS or "\x00" in message:
        raise SessionError("request_invalid")
    conversation = request.get("conversation") or []
    from bmd_guest.runtime import BrokerError, MAX_HISTORY_CHARS, MAX_HISTORY_MESSAGES, validate_history
    try:
        conversation = validate_history(conversation)
    except BrokerError:
        raise SessionError("conversation_invalid") from None
    try:
        config = broker.load_config(broker_config_path)
        with open(os.path.join(config["bmd_guest_checkout"], "prompts", "planning.txt" if planning else "onboarding.txt"), encoding="utf-8") as handle:
            template = handle.read()
    except (broker.BrokerError, OSError):
        raise SessionError("guest_not_configured") from None
    config["evidence"] = {}          # no research data on this channel (L7.14, L7.16 note)
    context = (template.replace("@@PARTICIPANT@@", participant)
               .replace("@@POLICY@@", "%s %s, manifest %s" % ("bmd-lab/bmd-policy", policy.version, policy.digest))
               .replace("@@L9@@", (policy.section(9) or "(This policy version has no onboarding section.)").rstrip()))
    sink = _Sink()
    code, answer = broker.serve(config, message, history=conversation, context=context,
                                gate_words=(frozenset({"identity", "capabilities", "plan"}) if planning
                                            else ONBOARDING_GATE_WORDS), out=sink, **(serve_kwargs or {}))
    if answer is None:
        raise SessionError("guest_unavailable" if code == 1 else "guest_refused_to_start")
    updated = conversation + [{"role": "user", "content": message}, {"role": "assistant", "content": answer}]
    updated = _trim(updated, MAX_HISTORY_MESSAGES, MAX_HISTORY_CHARS)
    return {"participant": participant, "guest_policy_copy": policy.identity(),
            "advice": {"text": answer, "status": ADVICE_STATUS, "generated_by": "BMD Guest, " + config["model"]},
            "conversation": updated}


class _Sink:
    def write(self, _text):
        return None


def run(word, participant, stdin, stdout, config_loader=load_config, policy_factory=Policy, broker=None,
        serve_kwargs=None, words=WORDS, channel="ssh"):
    try:
        if type(word) is not str or word not in WORDS or word not in words:
            raise SessionError("operation_not_permitted")
        if type(participant) is not str or _PARTICIPANT.fullmatch(participant) is None:
            raise SessionError("participant_not_configured")
        config = config_loader()
        policy = policy_factory(config)
        if word == "onboard":
            stdout.write(onboard_text(policy, participant, channel))
            stdout.flush()
            return 0
        request = _read_json(stdin)
        if word == "document":
            if set(request) != {"name"}:
                raise SessionError("request_invalid")
            reply = {"guest_policy_copy": policy.identity(), "name": request["name"],
                     "sha256_lf": policy.files.get(request["name"]), "text": policy.text(request["name"])}
        else:
            reply = ask(policy, participant, request, broker or _broker(), config["broker_config"], serve_kwargs)
    except SessionError as error:
        reply = {"error": str(error)}
        stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
        stdout.flush()
        return 1
    stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
    stdout.flush()
    return 0


def parse_words(value):
    words = tuple(value.split(",")) if value else WORDS
    if not words or len(set(words)) != len(words) or not set(words) <= set(WORDS):
        raise SystemExit("--words must be a comma-separated subset of: " + ",".join(WORDS))
    return words


def relay_request(command):
    """Split a relay's SSH_ORIGINAL_COMMAND "<word> <participant>"; anything else names no word."""
    parts = command.split(" ") if type(command) is str else []
    return (parts[0], parts[1]) if len(parts) == 2 else (None, None)


def main(argv=None):
    parser = argparse.ArgumentParser(description="BMD Guest participant entrypoint (forced command).")
    who = parser.add_mutually_exclusive_group(required=True)
    who.add_argument("--participant", help="the one participant this key belongs to")
    who.add_argument("--relay", action="store_true",
                     help="key of the BMD VM transport relay: each request names its authenticated participant")
    parser.add_argument("--words", default="", help="comma-separated subset of %s (default: all)" % ",".join(WORDS))
    parser.add_argument("--config", default=CONFIG_PATH)
    args = parser.parse_args(argv)
    words = parse_words(args.words)
    command = os.environ.get("SSH_ORIGINAL_COMMAND")
    if args.relay:
        word, participant, channel = *relay_request(command), "relay"
    else:
        word, participant, channel = command, args.participant, "ssh"
    sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))     # the bmd-guest checkout, for bmd_guest.runtime
    return run(word, participant, sys.stdin, sys.stdout, config_loader=lambda: load_config(args.config),
               words=words, channel=channel)


if __name__ == "__main__":
    sys.exit(main())
