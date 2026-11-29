"""Parse model action data into an immutable, closed read/planning request.

No transport, credential loading, filesystem access, subprocess execution or
dynamic tool registration belongs in this module. Successful validation grants
no OS or API authority. A future executor requires separate, PI-approved OS,
SSH, network and server-side enforcement; see SECURITY.md.
"""

import json
import math
import re
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping


MAX_REQUEST_BYTES = 3 * 1024 * 1024
MAX_STRUCTURE_BYTES = 2 * 1024 * 1024
MAX_DEPTH = 12
MAX_NODES = 1000
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_QUEUE = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
_WALLTIME = re.compile(r"[0-9]{1,4}:[0-5][0-9]:[0-5][0-9]\Z")


class PolicyError(ValueError):
    """A safe, constant error message; never includes untrusted input values."""


class Operation(Enum):
    IDENTITY = "compute_identity"
    CAPABILITIES = "compute_capabilities"
    PLAN = "compute_plan"


# This is a data catalogue, not an executor or an authority grant. There is no
# general HTTP/SSH operation and no model-provided URL, command or credential.
_OPERATIONS = MappingProxyType({operation.value: operation for operation in Operation})


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    return value


@dataclass(frozen=True)
class ReadRequest:
    operation: Operation
    payload: Mapping[str, Any]

    def payload_copy(self) -> dict:
        """Return plain data for a separately reviewed executor, never code."""
        return _thaw(self.payload)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PolicyError("Duplicate JSON field.")
        result[key] = value
    return result


def _integer(value):
    if len(value.lstrip("-")) > 19:
        raise PolicyError("JSON integer is too large.")
    return int(value)


def _float(value):
    number = float(value)
    if not math.isfinite(number):
        raise PolicyError("Non-finite JSON number.")
    return number


def _constant(_value):
    raise PolicyError("Non-finite JSON number.")


def _bounded_tree(value, depth=0, count=None):
    count = [0] if count is None else count
    count[0] += 1
    if depth > MAX_DEPTH or count[0] > MAX_NODES:
        raise PolicyError("Tool request is too complex.")
    if isinstance(value, dict):
        for item in value.values():
            _bounded_tree(item, depth + 1, count)
    elif isinstance(value, list):
        for item in value:
            _bounded_tree(item, depth + 1, count)


def _object(value, required, optional=()):
    if type(value) is not dict:
        raise PolicyError("Expected a JSON object.")
    keys = set(value)
    if not set(required) <= keys or not keys <= set(required) | set(optional):
        raise PolicyError("Missing or unapproved field.")


def _plan(arguments):
    # Shape/size checks only. Compute owns workflow availability, resource limits
    # and every scientific choice. Custom workflows are deliberately not exposed
    # in this initial protocol; adding them requires an explicit review.
    _object(arguments, ("structure", "desired_output"), ("resources",))
    structure = arguments["structure"]
    _object(structure, ("format", "text"))
    if structure["format"] not in ("poscar", "cif"):
        raise PolicyError("Unsupported structure format.")
    text = structure["text"]
    if type(text) is not str or not text.strip() or "\x00" in text:
        raise PolicyError("Invalid structure text.")
    if len(text.encode("utf-8")) > MAX_STRUCTURE_BYTES:
        raise PolicyError("Structure exceeds the size limit.")
    desired = arguments["desired_output"]
    if type(desired) is not str or _IDENTIFIER.fullmatch(desired) is None:
        raise PolicyError("Invalid Desired Output identifier.")
    resources = arguments.get("resources", {})
    _object(resources, (), ("cpus", "memory_gb", "walltime", "queue"))
    for key in ("cpus", "memory_gb"):
        if key in resources and (type(resources[key]) is not int or resources[key] <= 0):
            raise PolicyError("Invalid resource integer.")
    if "walltime" in resources and (
        type(resources["walltime"]) is not str
        or _WALLTIME.fullmatch(resources["walltime"]) is None
    ):
        raise PolicyError("Invalid walltime syntax.")
    if "queue" in resources and (
        type(resources["queue"]) is not str
        or _QUEUE.fullmatch(resources["queue"]) is None
    ):
        raise PolicyError("Invalid queue identifier.")
    payload = {
        "structure": dict(structure),
        "workflow": {"desired_output": desired},
    }
    if resources:
        payload["resources"] = dict(resources)
    return payload


def parse_model_action(raw: str) -> ReadRequest:
    """Validate JSON data. Never interpret model text as code or a command."""
    if type(raw) is not str:
        raise PolicyError("Expected JSON text.")
    try:
        encoded_size = len(raw.encode("utf-8"))
    except UnicodeError:
        raise PolicyError("Invalid Unicode.") from None
    if encoded_size > MAX_REQUEST_BYTES:
        raise PolicyError("Tool request exceeds the size limit.")
    try:
        document = json.loads(
            raw, object_pairs_hook=_pairs, parse_int=_integer,
            parse_float=_float, parse_constant=_constant,
        )
        _bounded_tree(document)
        _object(document, ("tool", "arguments"))
        name = document["tool"]
        if type(name) is not str or name not in _OPERATIONS:
            raise PolicyError("Operation is not exposed.")
        operation = _OPERATIONS[name]
        if operation is Operation.PLAN:
            payload = _plan(document["arguments"])
        else:
            _object(document["arguments"], ())
            payload = {}
        return ReadRequest(operation, _freeze(payload))
    except PolicyError:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        raise PolicyError("Invalid tool request.") from None


def require_plan_only_identity(identity: dict) -> None:
    """Check an authenticated server response; this never reads credentials.

    The future transport must actually authenticate and verify the response.
    A model-supplied identity document is never an attestation.
    """
    if type(identity) is not dict or identity.get("service") != "bmd-compute":
        raise PolicyError("Unexpected service identity.")
    if identity.get("api_version") != "v1" or identity.get("scopes") != ["plan"]:
        raise PolicyError("An exactly planning-only identity is required.")
