"""Load the single gateway operation and grant source used by the Buzz MCP."""

import json
from pathlib import Path

SOURCE = Path(__file__).with_name("gateway_ops.json")


def load():
    """Return the checked-in gateway operations, grants, and catalog source."""
    data = json.loads(SOURCE.read_text())
    if data.get("version") != 1:
        raise ValueError("unsupported_gateway_ops_source")
    return data


def bind_read(handlers, source=None):
    """Apply canonical summaries and parameter schemas to existing read handlers."""
    source = source or load()
    specs = {row["name"]: row for row in source["operations"] if row["kind"] == "read"}
    if set(handlers) - set(specs):
        raise ValueError("gateway_read_registry_drift")
    return {
        name: (
            spec["summary"],
            {key: (param["type"], param["required"]) for key, param in spec.get("parameters", {}).items()},
            handlers[name][2],
        )
        for name, spec in specs.items()
        if name in handlers
    }


def publish_registry(source=None):
    """Return canonical publish metadata in the server's existing tuple shape."""
    source = source or load()
    specs = (row for row in source["operations"] if row["kind"] == "publish")
    return {row["name"]: (row["summary"], row["event_type"], row["needs_case"], row["needs_reply"]) for row in specs}


def disabled_registry(source=None):
    """Return the operations that remain disabled and their existing reasons."""
    source = source or load()
    return {
        row["name"]: row["disabled_reason"]
        for row in source["operations"]
        if row["kind"] == "publish" and row.get("disabled_reason")
    }


def post_arguments(source=None):
    """Return the shared publish argument checker schema."""
    source = source or load()
    params = {}
    for row in source["operations"]:
        if row["kind"] != "publish":
            continue
        for key, schema in row["parameters"].items():
            kind = schema["type"]
            required = schema["required"]
            if key in params:
                if params[key][0] != kind:
                    raise ValueError("gateway_publish_parameter_drift")
                params[key] = (kind, params[key][1] and required)
            else:
                params[key] = (kind, required)
    return params
