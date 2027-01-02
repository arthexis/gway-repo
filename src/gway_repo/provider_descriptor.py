"""Export the existing MCP catalog strictly as local installation metadata."""

import json

from .mcp_stdio import TOOLS


def descriptor() -> dict:
    """Not a complete manifest, execution grant or registration request."""
    return {
        "schema_version": 1,
        "kind": "provider_tool_descriptor",
        "source_id": "repo",
        "tools": TOOLS,
    }


def main() -> None:
    print(json.dumps(descriptor(), sort_keys=True, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
