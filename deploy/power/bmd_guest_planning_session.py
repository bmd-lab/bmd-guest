#!/usr/bin/env python3
"""Separate, per-participant forced-command channel for read-only planning.

Install only after PI review. Bind a dedicated participant key with restrict
to this script and --participant <fixed-id>; never select it from request data.
The onboarding/relay entrypoint is unchanged and never calls planning=True.
No daemon, new transport, credential loader or scientific policy is added.
"""
import argparse
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("bmd_guest_session", os.path.join(HERE, "bmd_guest_session.py"))
session = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(session)
CONFIG_PATH = os.path.expanduser("~/.config/bmd-guest/planning-session.json")


def read_request(stdin):
    raw = stdin.read(session.MAX_STDIN_BYTES + 1)
    if len(raw) > session.MAX_STDIN_BYTES:
        raise session.SessionError("request_too_large")

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise session.SessionError("request_invalid")
            result[key] = value
        return result

    def constant(value):
        raise session.SessionError("request_invalid")

    try:
        document = json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, RecursionError):
        raise session.SessionError("request_invalid") from None
    if type(document) is not dict:
        raise session.SessionError("request_invalid")
    return document


def run(word, participant, stdin, stdout, config_loader=None, policy_factory=session.Policy, broker=None):
    trace = []
    try:
        if word != "ask":
            raise session.SessionError("operation_not_permitted")
        if type(participant) is not str or session._PARTICIPANT.fullmatch(participant) is None:
            raise session.SessionError("participant_not_configured")
        config = (config_loader or (lambda: session.load_config(CONFIG_PATH)))()
        policy = policy_factory(config)
        request = read_request(stdin)
        broker = broker or session._broker()

        def chat(settings, messages):
            last = messages[-1]["content"]
            if last.startswith("Tool result for compute_"):
                trace.append({"event": "tool_result_received_by_model", "content": last})
            content = broker.chat(settings, messages)
            trace.append({"event": "model_response", "content": content})
            return content

        def gate(settings, operation, data):
            event = {"event": "compute_call", "operation": operation,
                     "request": json.loads(data) if data else None}
            trace.append(event)
            try:
                response = broker.gate(settings, operation, data)
            except broker.BrokerError as error:
                event["error"] = str(error)
                raise
            # Preserve the real gate/API body, including Compute's digest and errors.
            event["response"] = response
            return response

        reply = session.ask(policy, participant, request, broker, config["broker_config"],
                            serve_kwargs={"chat_fn": chat, "gate_fn": gate}, planning=True)
        reply["channel"] = "planning"
        reply["tool_trace"] = trace
        code = 0
    except session.SessionError as error:
        reply, code = {"error": str(error), "channel": "planning", "tool_trace": trace}, 1
    stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
    stdout.flush()
    return code


def main(argv=None):
    parser = argparse.ArgumentParser(description="Restricted BMD Guest planning participant session.")
    parser.add_argument("--participant", required=True)
    parser.add_argument("--config", default=CONFIG_PATH)
    args = parser.parse_args(argv)
    sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
    return run(os.environ.get("SSH_ORIGINAL_COMMAND"), args.participant, sys.stdin, sys.stdout,
               config_loader=lambda: session.load_config(args.config))


if __name__ == "__main__":
    sys.exit(main())
