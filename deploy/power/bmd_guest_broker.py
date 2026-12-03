#!/usr/bin/env python3
"""BMD Guest broker: starts the network-less sandbox and is its only exit.

Runs on a POWER login node as bmdguest. It starts `bmd_guest.runtime` inside
bubblewrap with every namespace unshared (no network interface except
loopback), no credentials and only read-only binds, then serves exactly two
request kinds from the sandbox over a pipe:

    chat  -> POST <model_url>/v1/chat/completions (configured model, JSON mode; any
             OpenAI-compatible chat server, so the model can be replaced)
    gate  -> ssh -T ... -i <gate key> <vm_user>@<vm_host> identity|capabilities|plan

Everything else ends the session. The broker re-validates every request, so a
compromised runtime can still only talk to the model or run the three gate
words, which the VM enforces again (deploy/vm/bmd_guest_gate.py). The gate
key never enters the sandbox. Standard library only.

    python3 deploy/power/bmd_guest_broker.py --config ~/.config/bmd-guest/broker.json "question"
"""

import argparse
import contextlib
import grp
import json
import os
import pwd
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.request

GATE_WORDS = frozenset({"identity", "capabilities", "plan"})
PLAN_FIELDS = frozenset({"structure", "workflow", "resources"})
ROLES = frozenset({"system", "user", "assistant"})
MAX_LINE_BYTES = 16 * 1024 * 1024
MAX_CHAT_CHARS = 600000
MAX_MESSAGES = 400
MAX_PLAN_BYTES = 3 * 1024 * 1024
MAX_REPLY_BYTES = 16 * 1024 * 1024
_ALIAS = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_URL = re.compile(r"http://[A-Za-z0-9.-]+:[0-9]{1,5}\Z")
_HOST = re.compile(r"[A-Za-z0-9.-]{1,253}\Z")
_USER = re.compile(r"[a-z_][a-z0-9_-]{0,31}\Z")
_ACCOUNT = re.compile(r"[a-z_][a-z0-9_.-]{0,31}\Z")
_SAFE_PATH = re.compile(r"/[A-Za-z0-9._/+@-]*\Z")
# C0/C1 control characters except tab and newline: model text must not be able
# to send terminal escape sequences to the person reading the answer.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
CONFIG_FIELDS = {
    "model_url": str, "model": str, "max_tokens": int, "temperature": (int, float),
    "vm_host": str, "vm_user": str, "gate_key": str, "known_hosts": str,
    "bwrap": str, "ssh": str, "runtime_env": str, "runtime_python": str, "bmd_guest_checkout": str,
    "evidence": dict, "library": (str, type(None)), "credential_paths": list, "protected_paths": list,
    "max_steps": int, "timeout_s": int,
}
# Optional fields and their defaults. "vllm_url" is the earlier name of
# "model_url", still accepted so existing configurations keep working.
OPTIONAL_FIELDS = {"context_chars": 90000}
LEGACY_NAMES = {"vllm_url": "model_url"}
PATH_FIELDS = ("gate_key", "known_hosts", "bwrap", "ssh", "runtime_env", "runtime_python", "bmd_guest_checkout")


class BrokerError(Exception):
    """Safe, constant code."""


def load_config(path):
    try:
        with open(path, encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, ValueError):
        raise BrokerError("broker_not_configured") from None
    if type(config) is not dict:
        raise BrokerError("broker_not_configured")
    for old, new in LEGACY_NAMES.items():
        if old in config:
            if new in config:
                raise BrokerError("broker_not_configured")
            config[new] = config.pop(old)
    for key, default in OPTIONAL_FIELDS.items():
        if type(config.get(key, default)) is not int:
            raise BrokerError("broker_not_configured")
    optional = {key: config.pop(key, default) for key, default in OPTIONAL_FIELDS.items()}
    if set(config) != set(CONFIG_FIELDS):
        raise BrokerError("broker_not_configured")
    if not 8000 <= optional["context_chars"] <= 1_000_000:
        raise BrokerError("broker_not_configured")
    config.update(optional)
    for key, kind in CONFIG_FIELDS.items():
        if not isinstance(config[key], kind) or isinstance(config[key], bool):
            raise BrokerError("broker_not_configured")
    if (_URL.fullmatch(config["model_url"]) is None or _HOST.fullmatch(config["vm_host"]) is None
            or _USER.fullmatch(config["vm_user"]) is None
            or not 1 <= config["max_tokens"] <= 8192 or not 1 <= config["max_steps"] <= 64
            or not 10 <= config["timeout_s"] <= 7200):
        raise BrokerError("broker_not_configured")
    paths = [config[key] for key in PATH_FIELDS] + list(config["evidence"].values())
    paths += config["credential_paths"] + config["protected_paths"]
    paths += [config["library"]] if config["library"] else []
    if not all(type(path) is str and _SAFE_PATH.fullmatch(path) for path in paths):
        raise BrokerError("broker_not_configured")
    if not all(_ALIAS.fullmatch(alias) for alias in config["evidence"]):
        raise BrokerError("broker_not_configured")
    if not config["runtime_python"].startswith(config["runtime_env"].rstrip("/") + "/"):
        raise BrokerError("broker_not_configured")
    return config


def host_identity(getuid=os.getuid, geteuid=os.geteuid, getgid=os.getgid,
                  getpwuid=pwd.getpwuid, getgrgid=grp.getgrgid):
    """The broker's own verified account, resolved on the host (which may use
    LDAP/SSSD). Root, setuid mismatches and unsafe names are refused."""
    uid, gid = getuid(), getgid()
    if uid == 0 or uid != geteuid():
        raise BrokerError("identity_not_permitted")
    try:
        entry = getpwuid(uid)
    except KeyError:
        raise BrokerError("identity_unresolvable") from None
    if entry.pw_uid != uid or type(entry.pw_name) is not str or _ACCOUNT.fullmatch(entry.pw_name) is None:
        raise BrokerError("identity_not_permitted")
    try:
        group = getgrgid(gid).gr_name
    except KeyError:
        group = None
    if type(group) is not str or _ACCOUNT.fullmatch(group) is None:
        group = "g%d" % gid
    return {"uid": uid, "gid": gid, "user": entry.pw_name, "group": group}


def identity_files(identity):
    """Minimal read-only account files for the sandbox: exactly one user and
    one group, files-only name service (no SSSD/LDAP sockets are reachable)."""
    return {
        "/etc/passwd": "%s:x:%d:%d::/tmp:/sbin/nologin\n" % (
            identity["user"], identity["uid"], identity["gid"]),
        "/etc/group": "%s:x:%d:\n" % (identity["group"], identity["gid"]),
        "/etc/nsswitch.conf": "passwd: files\ngroup: files\nshadow: files\nhosts: files\n",
    }


@contextlib.contextmanager
def identity_pipes(identity):
    """Yield {destination: readable fd} holding the identity files. Nothing is
    written to disk; bubblewrap copies each pipe into a read-only file."""
    fds = {}
    try:
        for destination, text in identity_files(identity).items():
            read_fd, write_fd = os.pipe()
            fds[destination] = read_fd
            with os.fdopen(write_fd, "wb") as writer:
                writer.write(text.encode("ascii"))
        yield fds
    finally:
        for fd in fds.values():
            with contextlib.suppress(OSError):
                os.close(fd)


def sandbox_argv(config, data_fds, expected_user):
    """The complete sandbox command. Only read-only binds; no network.

    `data_fds` maps /etc/passwd, /etc/group and /etc/nsswitch.conf to pipe
    descriptors from identity_pipes(); the host's own copies are never bound.
    """
    if set(data_fds) != {"/etc/passwd", "/etc/group", "/etc/nsswitch.conf"}:
        raise BrokerError("identity_files_missing")
    if type(expected_user) is not str or _ACCOUNT.fullmatch(expected_user) is None:
        raise BrokerError("identity_not_permitted")
    argv = [config["bwrap"],
            "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
            "--clearenv", "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp",
            "--setenv", "LANG", "C.UTF-8", "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
            "--setenv", "PYTHONNOUSERSITE", "1",
            "--ro-bind", "/usr", "/usr"]
    for path in ("/bin", "/lib", "/lib64", "/sbin", "/etc/ld.so.cache", "/etc/localtime"):
        argv += ["--ro-bind-try", path, path]
    for destination in sorted(data_fds):
        argv += ["--ro-bind-data", str(data_fds[destination]), destination]
    argv += ["--ro-bind", config["runtime_env"], config["runtime_env"],
             "--ro-bind", config["bmd_guest_checkout"], "/opt/bmd-guest",
             "--tmpfs", "/tmp", "--proc", "/proc", "--dev", "/dev"]
    runtime_args = []
    for alias, directory in sorted(config["evidence"].items()):
        argv += ["--ro-bind", directory, "/evidence/" + alias]
        runtime_args += ["--evidence", alias + "=/evidence/" + alias]
    if config["library"]:
        argv += ["--ro-bind", config["library"], "/library"]
        runtime_args += ["--library", "/library"]
    for path in config["credential_paths"]:
        runtime_args += ["--credential-path", path]
    for path in config["protected_paths"]:
        runtime_args += ["--protected-path", path]
    argv += ["--chdir", "/opt/bmd-guest", config["runtime_python"], "-E", "-s", "-B",
             "-m", "bmd_guest.runtime",
             "--system-prompt", "/opt/bmd-guest/system_prompt.txt",
             "--tool-prompt", "/opt/bmd-guest/prompts/tool_protocol.txt",
             "--max-steps", str(config["max_steps"]), "--context-chars", str(config["context_chars"]),
             "--expected-user", expected_user] + runtime_args
    return argv


def gate_argv(config, word):
    if word not in GATE_WORDS:
        raise BrokerError("gate_word_not_permitted")
    return [config["ssh"], "-T", "-F", "/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
            "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile=" + config["known_hosts"],
            "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "ClearAllForwardings=yes", "-o", "ForwardAgent=no", "-o", "ForwardX11=no",
            "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4",
            "-i", config["gate_key"], "-l", config["vm_user"], "--", config["vm_host"], word]


def validate_chat(message):
    if set(message) != {"op", "messages"} or type(message["messages"]) is not list:
        raise BrokerError("chat_request_invalid")
    messages = message["messages"]
    if not 1 <= len(messages) <= MAX_MESSAGES:
        raise BrokerError("chat_request_invalid")
    total = 0
    for index, item in enumerate(messages):
        if (type(item) is not dict or set(item) != {"role", "content"} or item["role"] not in ROLES
                or type(item["content"]) is not str or (item["role"] == "system") != (index == 0)):
            raise BrokerError("chat_request_invalid")
        total += len(item["content"])
    if total > MAX_CHAT_CHARS:
        raise BrokerError("chat_request_too_large")
    return messages


def validate_gate(message, allowed_words=GATE_WORDS):
    if set(message) != {"op", "word", "input"} or message["word"] not in GATE_WORDS:
        raise BrokerError("gate_request_invalid")
    if message["word"] not in allowed_words:
        # A permitted word that this channel does not offer: refused, session continues.
        raise BrokerError("gate_word_not_offered")
    data = message["input"]
    if message["word"] != "plan":
        if data is not None:
            raise BrokerError("gate_request_invalid")
        return message["word"], b""
    if type(data) is not dict or not {"structure", "workflow"} <= set(data) or not set(data) <= PLAN_FIELDS:
        raise BrokerError("gate_request_invalid")
    raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
    if len(raw) > MAX_PLAN_BYTES:
        raise BrokerError("gate_request_too_large")
    return "plan", raw


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def chat(config, messages, opener=_OPENER):
    body = json.dumps({"model": config["model"], "messages": messages, "max_tokens": config["max_tokens"],
                       "temperature": config["temperature"],
                       "response_format": {"type": "json_object"}}).encode("utf-8")
    request = urllib.request.Request(config["model_url"] + "/v1/chat/completions", data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with opener.open(request, timeout=600) as response:
            payload = response.read(MAX_REPLY_BYTES + 1)
    except (urllib.error.URLError, OSError):
        raise BrokerError("model_unavailable") from None
    if len(payload) > MAX_REPLY_BYTES:
        raise BrokerError("model_reply_too_large")
    try:
        content = json.loads(payload)["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise BrokerError("model_reply_malformed") from None
    if type(content) is not str:
        raise BrokerError("model_reply_malformed")
    return content


def gate(config, word, data, run=subprocess.run):
    env = {"PATH": "/usr/bin:/bin", "HOME": os.path.expanduser("~"), "LANG": "C.UTF-8"}
    try:
        completed = run(gate_argv(config, word), input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        env=env, timeout=300, check=False, shell=False)
    except (OSError, subprocess.SubprocessError):
        raise BrokerError("gate_unavailable") from None
    if len(completed.stdout) > MAX_REPLY_BYTES:
        raise BrokerError("gate_reply_too_large")
    try:
        reply = json.loads(completed.stdout)
    except ValueError:
        raise BrokerError("gate_unavailable") from None
    if type(reply) is not dict or type(reply.get("ok")) is not bool:
        raise BrokerError("gate_unavailable")
    return reply


def terminal_safe(text):
    return _CONTROL.sub("\ufffd", text)


def serve(config, question, popen=subprocess.Popen, chat_fn=chat, gate_fn=gate, out=sys.stdout,
          identity_fn=host_identity, trace=None, history=None, context=None, gate_words=GATE_WORDS):
    """Run one session. Returns (exit code, final text or None)."""
    try:
        identity = identity_fn()
    except BrokerError as error:
        out.write("BMD Guest refused to start: %s\n" % error)
        return 2, None
    with identity_pipes(identity) as fds:
        process = popen(sandbox_argv(config, fds, identity["user"]), stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                        close_fds=True, pass_fds=tuple(fds.values()))
    watchdog = threading.Timer(config["timeout_s"], process.kill)
    watchdog.daemon = True
    watchdog.start()

    def reply(message):
        process.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
        process.stdin.flush()

    steps, result = 0, (1, None)
    try:
        first = {"op": "question", "text": question}
        if history:
            first["history"] = history
        if context:
            first["context"] = context
        reply(first)
        while True:
            line = process.stdout.readline(MAX_LINE_BYTES + 1)
            if not line or len(line) > MAX_LINE_BYTES:
                result = (1, None)
                break
            try:
                message = json.loads(line)
            except (ValueError, RecursionError):
                result = (1, None)
                break
            op = message.get("op") if type(message) is dict else None
            if op == "final" and type(message.get("text")) is str:
                result = (0, message["text"])
                break
            if op == "abort":
                out.write("BMD Guest refused to start: %s %s\n" % (
                    terminal_safe(str(message.get("error"))[:64]), json.dumps(message.get("findings", []))[:2000]))
                result = (2, None)
                break
            steps += 1
            if steps > 2 * config["max_steps"] + 4 or op not in ("chat", "gate"):
                result = (1, None)
                break
            try:
                if op == "chat":
                    content = chat_fn(config, validate_chat(message))
                    if trace is not None:
                        trace.write("[model] %s\n" % terminal_safe(content[:600]))
                    reply({"ok": True, "content": content})
                else:
                    word, data = validate_gate(message, gate_words)
                    gate_reply = gate_fn(config, word, data)
                    if trace is not None:
                        trace.write("[gate] %s -> ok=%s\n" % (word, gate_reply.get("ok")))
                    reply({"ok": True, "reply": gate_reply})
            except BrokerError as error:
                if str(error).endswith("_invalid"):
                    result = (1, None)
                    break
                reply({"ok": False, "error": str(error)})
    except (BrokenPipeError, OSError):
        result = (1, None)
    finally:
        watchdog.cancel()
        if process.poll() is None:
            process.kill()
        process.wait()
        for stream in (process.stdin, process.stdout):
            try:
                stream.close()
            except (OSError, ValueError):
                pass
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Ask BMD Guest one question (read-only).")
    parser.add_argument("--config", default=os.path.expanduser("~/.config/bmd-guest/broker.json"))
    parser.add_argument("--trace", action="store_true",
                        help="print each model action and gate call to stderr (no secrets are involved)")
    parser.add_argument("question")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
    except BrokerError as error:
        print("error: %s" % error, file=sys.stderr)
        return 1
    code, answer = serve(config, args.question, trace=sys.stderr if args.trace else None)
    if answer is not None:
        print(terminal_safe(answer))
    elif code == 1:
        print("BMD Guest ended without an answer (protocol, timeout or step limit).", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
