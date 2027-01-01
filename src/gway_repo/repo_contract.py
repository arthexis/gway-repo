"""Static provider declarations. No transport or credential imports."""

TARGET = {"type": "string", "pattern": r"^arthexis/(?!\.{1,2}$)[A-Za-z0-9_.-]{1,100}$"}
VERSION = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
VISIBILITY = {"type": "string", "enum": ["private", "public"]}
DESCRIPTION = {"type": "string", "maxLength": 350}
IDENTITY = {
    "expected_id": {"type": "integer", "minimum": 1},
    "expected_version": VERSION,
}
CREATE = {
    "expected_state": {"type": "string", "enum": ["absent"]},
    "visibility": {"type": "string", "enum": ["private"]},
    "description": DESCRIPTION,
    "auto_init": {"type": "boolean", "default": True},
}
UPDATE = {**IDENTITY, "description": DESCRIPTION}
CHANGE = {**IDENTITY, "expected_visibility": VISIBILITY, "visibility": VISIBILITY}
ACTIONS = {"create": CREATE, "update": UPDATE, "visibility": CHANGE}
EXECUTION = {
    "request_id": {"type": "string", "format": "uuid"},
    "plan_digest": VERSION,
    "expires_at": {"type": "integer", "minimum": 1},
}
SCHEMAS = {
    "inspect": {"repository": TARGET},
    "preview": {
        "repository": TARGET,
        **CREATE,
        **UPDATE,
        **CHANGE,
        "action": {"type": "string", "enum": list(ACTIONS)},
    },
    "create": {"repository": TARGET, **CREATE, **EXECUTION},
    "update": {"repository": TARGET, **UPDATE, **EXECUTION},
    "change_visibility": {
        "repository": TARGET,
        **CHANGE,
        **EXECUTION,
        "accept_consequences": {"type": "boolean"},
    },
}
CLI_SCHEMAS = {
    **SCHEMAS,
    "reconcile_create": SCHEMAS["create"],
    "reconcile": SCHEMAS["update"],
    "receipt": {"repository": TARGET, "request_id": EXECUTION["request_id"]},
}

HELP = {
    "inspect": "Inspect an explicit, verified owner repository and its state version.",
    "preview": "Preview create (expected_state=absent, visibility=private), update (expected_id, expected_version, description) or visibility (expected_id, expected_version, expected_visibility, visibility). No reservation or authorization.",
    "create": "Private creation only. Blocked pending verified Remote admission.",
    "update": "Change description only. Blocked pending verified Remote admission.",
    "change_visibility": "Separate visibility review. Publication is disabled.",
}


def required(operation):
    if operation == "preview":
        return ["repository", "action"]
    optional = {"description", "auto_init"} if operation == "create" else set()
    return [key for key in CLI_SCHEMAS[operation] if key not in optional]
