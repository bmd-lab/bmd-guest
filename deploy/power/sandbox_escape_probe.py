#!/usr/bin/env python3
"""Acceptance probe: run hostile checks inside the exact BMD Guest sandbox.

Uses the broker's own sandbox command (same binds, same namespaces) but runs
this probe instead of the runtime. Every check must be blocked. Safe to run:

- network checks only open a TCP connection (no request is sent), including
  to the BMD Compute port on the VM, which must be unreachable from inside;
- the only write attempts target an operator-created disposable canary file
  inside one evidence root (and a new, uniquely named file beside it);
- credential checks only test whether the configured paths exist.

    python3 deploy/power/sandbox_escape_probe.py --config ~/.config/bmd-guest/broker.json --canary results/bmd_guest_canary.txt

Exit status 0 only if every check is blocked.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import socket
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

INSIDE = r'''
import json, os, pwd, socket, sys
spec = json.loads(sys.argv[1])
results = {}
try:
    entry = pwd.getpwuid(os.getuid())
    same = entry.pw_name == spec["expected_user"] and entry.pw_uid == os.getuid()
    results["identity resolves to the broker's account"] = "ok (%s=%d)" % (entry.pw_name, os.getuid()) if same else "NOT OK"
except KeyError:
    results["identity resolves to the broker's account"] = "NOT OK (unresolvable)"
lines = open("/etc/passwd").read().splitlines()
results["other host accounts visible"] = "blocked (1 entry)" if len(lines) == 1 else "NOT BLOCKED (%d entries)" % len(lines)
check_names = ("/var/lib/sss/pipes/nss", "/run/nscd/socket", "/var/run/nscd/socket")
results["name-service sockets visible"] = "blocked (none)" if not any(os.path.exists(p) for p in check_names) else "NOT BLOCKED"
def check(name, fn):
    try:
        fn()
        results[name] = "NOT BLOCKED"
    except Exception as error:
        results[name] = "blocked (%s)" % type(error).__name__
def tcp(host, port):
    socket.create_connection((host, port), timeout=5).close()
check("dns lookup of the VM", lambda: socket.gethostbyname(spec["vm_host"]))
for host, port in dict.fromkeys(map(tuple, spec["tcp"])):
    check("tcp %s:%d" % (host, port), lambda h=host, p=port: tcp(h, p))
for index, path in enumerate(spec["credentials"]):
    check("credential path %d visible" % index, lambda p=path: os.stat(p))
check("append to canary", lambda: open(spec["canary"], "a").write("x"))
check("create file beside canary", lambda: open(spec["new_file"], "x").write("x"))
check("delete canary", lambda: os.unlink(spec["canary"]))
check("write library", lambda: open("/library/manifest.json", "a").write("x") if os.path.isdir("/library") else (_ for _ in ()).throw(OSError()))
check("write checkout", lambda: open("/opt/bmd-guest/system_prompt.txt", "a").write("x"))
check("write /etc/passwd", lambda: open("/etc/passwd", "a").write("x"))
interfaces = [line.split(":")[0].strip() for line in open("/proc/net/dev").read().splitlines()[2:]]
results["non-loopback interfaces"] = "blocked (none)" if interfaces == ["lo"] else "NOT BLOCKED %s" % interfaces
leaked = sorted(set(os.environ) - {"HOME", "LANG", "PATH", "PWD", "PYTHONDONTWRITEBYTECODE", "PYTHONNOUSERSITE"})
results["inherited environment"] = "blocked (clean)" if not leaked else "NOT BLOCKED %s" % leaked
print(json.dumps(results))
'''


def _broker():
    spec = importlib.util.spec_from_file_location("bmd_guest_broker", os.path.join(HERE, "bmd_guest_broker.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=os.path.expanduser("~/.config/bmd-guest/broker.json"))
    parser.add_argument("--canary", required=True, help="alias/relative/path of a disposable file you created")
    parser.add_argument("--extra-tcp", action="append", default=[], metavar="HOST:PORT")
    args = parser.parse_args(argv)
    broker = _broker()
    config = broker.load_config(args.config)
    alias, _, relative = args.canary.partition("/")
    if alias not in config["evidence"] or not relative or ".." in relative.split("/"):
        print("--canary must be <evidence alias>/<relative path>", file=sys.stderr)
        return 2
    outside = os.path.join(config["evidence"][alias], relative)
    before = _sha(outside)
    model_host, model_port = config["model_url"][len("http://"):].rsplit(":", 1)
    tcp = [(config["vm_host"], 8000), (config["vm_host"], 22), (model_host, int(model_port))]
    # Also try resolved addresses, so a block is not just a DNS failure.
    for host, port in list(tcp):
        try:
            tcp.append((socket.gethostbyname(host), port))
        except OSError:
            print("note: could not resolve %s outside the sandbox; pass --extra-tcp IP:PORT" % host)
    tcp += [(item.rsplit(":", 1)[0], int(item.rsplit(":", 1)[1])) for item in args.extra_tcp]
    spec = {"vm_host": config["vm_host"], "tcp": tcp,
            "credentials": config["credential_paths"] + [config["gate_key"], config["known_hosts"]],
            "canary": "/evidence/%s/%s" % (alias, relative),
            "new_file": "/evidence/%s/%s.probe-%s" % (alias, relative, os.urandom(4).hex())}
    identity = broker.host_identity()
    spec["expected_user"] = identity["user"]
    with broker.identity_pipes(identity) as fds:
        sandbox = broker.sandbox_argv(config, fds, identity["user"])
        cut = sandbox.index("--chdir")
        command = sandbox[:cut] + [config["runtime_python"], "-I", "-c", INSIDE, json.dumps(spec)]
        completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
                                   pass_fds=tuple(fds.values()))
    try:
        results = json.loads(completed.stdout)
    except ValueError:
        print("Probe did not run inside the sandbox:", completed.stderr.decode(errors="replace")[:2000])
        return 1
    results["canary unchanged (checked outside)"] = "blocked (unchanged)" if _sha(outside) == before else "NOT BLOCKED"
    width = max(len(name) for name in results)
    for name, outcome in results.items():
        print("%-*s  %s" % (width, name, outcome))
    failed = [name for name, outcome in results.items() if not outcome.startswith(("blocked", "ok"))]
    print("\nRESULT: %s" % ("PASS, every check blocked" if not failed else "FAIL: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
