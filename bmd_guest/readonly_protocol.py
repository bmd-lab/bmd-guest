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
from typing import Any, Mapping, Union


MAX_REQUEST_BYTES = 3 * 1024 * 1024
MAX_STRUCTURE_BYTES = 2 * 1024 * 1024
MAX_ANSWER_BYTES = 64 * 1024
MAX_PATH_BYTES = 4096
MAX_PATH_SEGMENTS = 32
MAX_READ_BYTES = 256 * 1024
DEFAULT_READ_BYTES = 64 * 1024
MAX_OFFSET = 2 ** 53
MAX_QUERY_CHARS = 500
MAX_SEARCH_RESULTS = 10
DEFAULT_SEARCH_RESULTS = 5
MAX_DEPTH = 12
MAX_NODES = 1000
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_QUEUE = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
_CHUNK_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}:[0-9]{5}\Z")
_WALLTIME = re.compile(r"[0-9]{1,4}:[0-5][0-9]:[0-5][0-9]\Z")
# One path segment: no separator, no leading dot (so no ".", "..", or hidden
# files such as .ssh, .git, .netrc), no shell or glob metacharacters.
_SEGMENT = re.compile(r"[A-Za-z0-9_+=,@-][A-Za-z0-9._+=,@-]{0,254}\Z")
# Defence in depth only: the OS sandbox must make credentials unreachable.
# Matched case-insensitively against every segment.
_SENSITIVE_NAME_PARTS = (
    "token", "secret", "credential", "passw", "netrc", "authorized_keys",
    "known_hosts", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
    ".pem", ".key", ".p12", ".pfx", ".kdbx", ".gpg", ".asc",
)


class PolicyError(ValueError):
    """A safe, constant error message; never includes untrusted input values."""


class Operation(Enum):
    IDENTITY = "compute_identity"
    CAPABILITIES = "compute_capabilities"
    PLAN = "compute_plan"
    EVIDENCE_LIST = "evidence_list"
    EVIDENCE_READ = "evidence_read"
    REFERENCE_SEARCH = "reference_search"
    REFERENCE_READ = "reference_read"


# This is a data catalogue, not an executor or an authority grant. There is no
# general HTTP/SSH operation and no model-provided URL, command or credential.
_OPERATIONS = MappingProxyType({operation.value: operation for operation in Operation})

# The only transport each operation may ever use. A future executor must map
# operations through this table and nothing else. Compute operations go to the
# VM gate (deploy/vm/bmd_guest_gate.py) over one SSH key that sshd binds to the
# gate with `restrict`, so the runtime has no network path to any Compute or
# browser route. The second element is the literal gate word; the gate itself
# only ever calls GET /api/v1/identity, POST /api/v1/plans and the fixed
# capability producer. Compute's `read` scope is deliberately not used (its
# observation route writes records and contacts POWER). The capability and
# plan `section` arguments only select from the returned JSON client-side.
# Evidence is read through the local contained reader from operator-configured
# read-only roots, and references from the operator-built library, also
# mounted read-only.
TRANSPORTS = MappingProxyType({
    Operation.IDENTITY: ("vm_gate", "identity"),
    Operation.CAPABILITIES: ("vm_gate", "capabilities"),
    Operation.PLAN: ("vm_gate", "plan"),
    Operation.EVIDENCE_LIST: ("local_readonly_evidence", None),
    Operation.EVIDENCE_READ: ("local_readonly_evidence", None),
    Operation.REFERENCE_SEARCH: ("local_readonly_library", None),
    Operation.REFERENCE_READ: ("local_readonly_library", None),
})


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


@dataclass(frozen=True)
class Advice:
    """A final answer. It is conversation text only: nothing dispatches it,
    publishes it, opens an issue or PR, or applies a recommendation."""

    text: str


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


def _identifier(value, message):
    if type(value) is not str or _IDENTIFIER.fullmatch(value) is None:
        raise PolicyError(message)
    return value


def _bounded_int(value, low, high, message):
    if type(value) is not int or not low <= value <= high:
        raise PolicyError(message)
    return value


def is_sensitive_name(name: str) -> bool:
    lowered = name.lower()
    return any(part in lowered for part in _SENSITIVE_NAME_PARTS)


def validate_relative_path(path: Any, allow_empty: bool = False) -> tuple:
    """Return the path's segments, or fail. Never touches the filesystem.

    Only relative POSIX paths of plain segments are accepted: no absolute
    paths, drive letters, backslashes, "." or "..", hidden files, NUL, empty
    segments or names that look like credentials.
    """
    if type(path) is not str:
        raise PolicyError("Invalid evidence path.")
    if path == "":
        if allow_empty:
            return ()
        raise PolicyError("Invalid evidence path.")
    if len(path.encode("utf-8", "surrogatepass")) > MAX_PATH_BYTES:
        raise PolicyError("Evidence path exceeds the size limit.")
    segments = path.split("/")
    if len(segments) > MAX_PATH_SEGMENTS:
        raise PolicyError("Evidence path is too deep.")
    for segment in segments:
        if _SEGMENT.fullmatch(segment) is None:
            raise PolicyError("Invalid evidence path.")
        if is_sensitive_name(segment):
            raise PolicyError("Evidence path is not permitted.")
    return tuple(segments)


def _plan(arguments):
    # Shape/size checks only. Compute owns workflow availability, resource limits
    # and every scientific choice. Custom workflows are deliberately not exposed
    # in this initial protocol; adding them requires an explicit review.
    # `section` never reaches Compute: the runtime uses it to return one
    # section of the plan response it already holds.
    _object(arguments, ("structure", "desired_output"), ("resources", "section"))
    structure = arguments["structure"]
    _object(structure, ("format", "text"))
    if structure["format"] not in ("poscar", "cif"):
        raise PolicyError("Unsupported structure format.")
    text = structure["text"]
    if type(text) is not str or not text.strip() or "\x00" in text:
        raise PolicyError("Invalid structure text.")
    if len(text.encode("utf-8")) > MAX_STRUCTURE_BYTES:
        raise PolicyError("Structure exceeds the size limit.")
    desired = _identifier(arguments["desired_output"], "Invalid Desired Output identifier.")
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
    if "section" in arguments:
        payload["section"] = _identifier(arguments["section"], "Invalid plan section.")
    return payload


def _no_arguments(arguments):
    _object(arguments, ())
    return {}


def _capabilities(arguments):
    _object(arguments, (), ("section",))
    if "section" in arguments:
        return {"section": _identifier(arguments["section"], "Invalid capability section.")}
    return {}


def _evidence_list(arguments):
    _object(arguments, ("root",), ("path",))
    root = _identifier(arguments["root"], "Invalid evidence root.")
    segments = validate_relative_path(arguments.get("path", ""), allow_empty=True)
    return {"root": root, "path": "/".join(segments)}


def _evidence_read(arguments):
    _object(arguments, ("root", "path"), ("offset", "max_bytes"))
    root = _identifier(arguments["root"], "Invalid evidence root.")
    segments = validate_relative_path(arguments["path"])
    offset = _bounded_int(arguments.get("offset", 0), 0, MAX_OFFSET, "Invalid read offset.")
    size = _bounded_int(arguments.get("max_bytes", DEFAULT_READ_BYTES), 1, MAX_READ_BYTES,
                        "Invalid read size.")
    return {"root": root, "path": "/".join(segments), "offset": offset, "max_bytes": size}


def _reference_search(arguments):
    _object(arguments, ("query",), ("limit", "authority"))
    query = arguments["query"]
    if type(query) is not str or not query.strip() or "\x00" in query or len(query) > MAX_QUERY_CHARS:
        raise PolicyError("Invalid reference query.")
    payload = {"query": query, "limit": _bounded_int(
        arguments.get("limit", DEFAULT_SEARCH_RESULTS), 1, MAX_SEARCH_RESULTS, "Invalid result limit.")}
    if "authority" in arguments:
        payload["authority"] = _identifier(arguments["authority"], "Invalid authority filter.")
    return payload


def _reference_read(arguments):
    _object(arguments, ("chunk",))
    chunk = arguments["chunk"]
    if type(chunk) is not str or _CHUNK_ID.fullmatch(chunk) is None:
        raise PolicyError("Invalid reference passage identifier.")
    return {"chunk": chunk}


_PARSERS = MappingProxyType({
    Operation.IDENTITY: _no_arguments,
    Operation.CAPABILITIES: _capabilities,
    Operation.PLAN: _plan,
    Operation.EVIDENCE_LIST: _evidence_list,
    Operation.EVIDENCE_READ: _evidence_read,
    Operation.REFERENCE_SEARCH: _reference_search,
    Operation.REFERENCE_READ: _reference_read,
})


def _decode(raw):
    if type(raw) is not str:
        raise PolicyError("Expected JSON text.")
    try:
        encoded_size = len(raw.encode("utf-8"))
    except UnicodeError:
        raise PolicyError("Invalid Unicode.") from None
    if encoded_size > MAX_REQUEST_BYTES:
        raise PolicyError("Tool request exceeds the size limit.")
    document = json.loads(
        raw, object_pairs_hook=_pairs, parse_int=_integer,
        parse_float=_float, parse_constant=_constant,
    )
    _bounded_tree(document)
    return document


def _tool_request(document):
    _object(document, ("tool", "arguments"))
    name = document["tool"]
    if type(name) is not str or name not in _OPERATIONS:
        raise PolicyError("Operation is not exposed.")
    operation = _OPERATIONS[name]
    return ReadRequest(operation, _freeze(_PARSERS[operation](document["arguments"])))


def _advice(document):
    _object(document, ("final",))
    final = document["final"]
    _object(final, ("text",))
    text = final["text"]
    if type(text) is not str or not text.strip() or "\x00" in text:
        raise PolicyError("Invalid final answer.")
    if len(text.encode("utf-8")) > MAX_ANSWER_BYTES:
        raise PolicyError("Final answer exceeds the size limit.")
    return Advice(text)


def _guarded(function, raw):
    try:
        return function(_decode(raw))
    except PolicyError:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        raise PolicyError("Invalid tool request.") from None


def parse_model_action(raw: str) -> ReadRequest:
    """Validate JSON data. Never interpret model text as code or a command."""
    return _guarded(_tool_request, raw)


def parse_model_turn(raw: str) -> Union[ReadRequest, Advice]:
    """Accept exactly one tool request or one final answer, never both.

    A final answer is inert text. Tool syntax inside it is not parsed or run.
    """
    def classify(document):
        if type(document) is dict and set(document) == {"final"}:
            return _advice(document)
        return _tool_request(document)
    return _guarded(classify, raw)


def require_plan_only_identity(identity: dict, expected_principal: str) -> None:
    """Check an authenticated server response; this never reads credentials.

    The future transport must actually authenticate and verify the response.
    A model-supplied identity document is never an attestation. The principal
    is the operator-configured dedicated observer principal, so that a shared
    or personal planning token is not silently accepted.
    """
    if type(expected_principal) is not str or not expected_principal:
        raise PolicyError("An expected principal must be configured.")
    if type(identity) is not dict or identity.get("service") != "bmd-compute":
        raise PolicyError("Unexpected service identity.")
    if identity.get("api_version") != "v1" or identity.get("scopes") != ["plan"]:
        raise PolicyError("An exactly planning-only identity is required.")
    if identity.get("principal") != expected_principal:
        raise PolicyError("Unexpected API principal.")
