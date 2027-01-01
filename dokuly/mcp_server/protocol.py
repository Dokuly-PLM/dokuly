"""
Model Context Protocol (MCP) over Streamable HTTP, stateless, JSON responses only.

Implements the subset of MCP Dokuly needs: initialize, ping, tools/list and
tools/call. See https://modelcontextprotocol.io/specification
"""

import json
import logging

from django.db import transaction

from .policy import ToolError
from .tools import TOOLS, validate_arguments

logger = logging.getLogger(__name__)

SUPPORTED_PROTOCOL_VERSIONS = ["2025-06-18", "2025-03-26", "2024-11-05"]
SERVER_VERSION = "1.0.0"

INSTRUCTIONS = (
    "Dokuly is a product lifecycle management (PLM) system with parts, PCBAs, assemblies and documents. "
    "Every action runs as the Dokuly user who created the access token, with that user's role, apps and "
    "project memberships. Items are identified by database id; use search_items to find ids. "
    "Released items are immutable: to change one, call create_new_revision and edit the new Draft revision. "
    "Releasing, approving, archiving, deleting items and all admin settings are only possible in the Dokuly web app."
)

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602


def _error(message_id, code, message):
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}}


def _result(message_id, result):
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def _tool_result(payload, is_error=False):
    text = payload if isinstance(payload, str) else json.dumps(payload, default=str, ensure_ascii=False)
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _visible_tools(ctx):
    return [t for t in TOOLS.values() if ctx.can_write or not t.writes]


def _initialize(ctx, params):
    requested = params.get("protocolVersion")
    version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
    return {
        "protocolVersion": version,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": "dokuly", "title": "Dokuly PLM", "version": SERVER_VERSION},
        "instructions": INSTRUCTIONS,
    }


def _call_tool(ctx, params):
    name = params.get("name")
    tool = TOOLS.get(name)
    if tool is None:
        return None
    arguments = params.get("arguments") or {}

    logger.info("MCP tool call: user=%s token=%s tool=%s", ctx.user.id, ctx.token.id, name)
    try:
        validate_arguments(tool.input_schema, arguments)
        if tool.writes:
            ctx.require_write()
        # One tool call is one transaction: a failure part-way leaves nothing behind.
        with transaction.atomic():
            payload = tool.handler(ctx, arguments)
        return _tool_result(payload)
    except ToolError as e:
        return _tool_result(str(e), is_error=True)
    except Exception:
        logger.exception("MCP tool %s failed for user %s", name, ctx.user.id)
        return _tool_result("Internal error while running the tool.", is_error=True)


def handle_message(ctx, message):
    """Handle one JSON-RPC message. Returns a response dict, or None for notifications."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, INVALID_REQUEST, "Invalid JSON-RPC message.")

    method = message.get("method")
    message_id = message.get("id")
    is_notification = "id" not in message

    if method is None:
        # A response from the client to a server request; this server sends none.
        return None
    if is_notification:
        return None

    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _error(message_id, INVALID_PARAMS, "params must be an object.")

    if method == "initialize":
        return _result(message_id, _initialize(ctx, params))
    if method == "ping":
        return _result(message_id, {})
    if method == "tools/list":
        return _result(message_id, {"tools": [t.to_mcp() for t in _visible_tools(ctx)]})
    if method == "tools/call":
        result = _call_tool(ctx, params)
        if result is None:
            return _error(message_id, INVALID_PARAMS, f"Unknown tool: {params.get('name')}")
        return _result(message_id, result)
    return _error(message_id, METHOD_NOT_FOUND, f"Method not found: {method}")


def handle_body(ctx, body):
    """
    Handle a POST body. Returns (status, payload); payload None means no body (202).
    """
    try:
        data = json.loads(body or b"")
    except (ValueError, UnicodeDecodeError):
        return 400, _error(None, PARSE_ERROR, "Parse error.")

    if isinstance(data, list):
        if not data:
            return 400, _error(None, INVALID_REQUEST, "Empty batch.")
        responses = [r for r in (handle_message(ctx, m) for m in data) if r is not None]
        return (200, responses) if responses else (202, None)

    response = handle_message(ctx, data)
    return (200, response) if response is not None else (202, None)
