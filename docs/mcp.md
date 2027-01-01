# AI assistants (MCP)

Dokuly has a built-in [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server. It lets AI assistants such as Mistral Vibe, Claude Code, Cursor or Claude Desktop search and read your PLM data, and, if you allow it, create and edit unreleased items.

---

## What the assistant can and cannot do

The assistant acts **as you**. The same rules apply as when you use Dokuly in the browser:

- It sees only items in projects you are a member of, and items that are in no project.
- Your role and enabled apps apply. Viewer accounts are always read-only.
- **Released items cannot be changed.** To change a released item, the assistant creates a new revision and edits that Draft revision.
- It **cannot release, approve, archive or delete** items. Do these in Dokuly yourself, where the release rules are checked.
- It has **no access to admin settings** (users, roles, API keys, integrations, rules), even if you are an admin. Admin settings are only available in the admin dashboard.
- Changes made through MCP appear in the item's traceability log under your name.

### Available tools

| Tool | What it does |
| --- | --- |
| `whoami` | Shows the user, role and token scope the connection uses |
| `list_projects` | Lists your projects |
| `search_items` | Searches parts, PCBAs, assemblies and documents |
| `get_item` | Gets the details of one item |
| `get_bom` | Gets the BOM of an assembly or PCBA |
| `list_part_types`, `list_document_options` | Lists part types, document prefixes and protection levels |
| `create_part`, `create_pcba`, `create_assembly`, `create_document` | Creates a new Draft item *(read/write tokens only)* |
| `update_item` | Edits text fields of an unreleased item *(read/write tokens only)* |
| `create_new_revision` | Creates a Draft revision of a released item *(read/write tokens only)* |
| `add_bom_item`, `update_bom_item`, `remove_bom_item` | Edits the BOM of an unreleased assembly or PCBA *(read/write tokens only)* |

---

## Creating an access token

1. Open **My Profile**.
2. In the **AI access (MCP)** card, name the token after the client you will use it in, for example *Mistral Vibe on my laptop*.
3. Choose **Read only** or **Read and write**, and when the token should expire.
4. Click **Create token** and copy it. It is shown only once.

Create one token per client, so you can revoke each one on its own. Revoking a token cuts off the client immediately.

MCP tokens work only with the MCP server. They cannot be used with the REST API, and API keys cannot be used with the MCP server.

---

## Connecting a client

The server URL is `https://<your-dokuly-domain>/mcp/`. It is also shown in the AI access card on your profile.

### Mistral Vibe

```bash
vibe mcp add dokuly \
  --url https://<your-dokuly-domain>/mcp/ \
  --api-key-env DOKULY_MCP_TOKEN
```

Then put the token in `~/.vibe/.env` and restart Vibe:

```
DOKULY_MCP_TOKEN=<your-token>
```

Vibe sends it as `Authorization: Bearer <token>`, which is what Dokuly expects. Using `--api-key-env` keeps the token out of `config.toml`; `--header` stores it in plaintext. Run `/mcp` in Vibe to check the connection.

Equivalently, add this to `~/.vibe/config.toml` (or `.vibe/config.toml` for one project):

```toml
[[mcp_servers]]
name = "dokuly"
transport = "streamable-http"
url = "https://<your-dokuly-domain>/mcp/"

[mcp_servers.auth]
type = "static"
api_key_env = "DOKULY_MCP_TOKEN"
```

### Claude Code

```bash
claude mcp add --transport http dokuly https://<your-dokuly-domain>/mcp/ \
  --header "Authorization: Bearer <your-token>"
```

### Cursor and other clients that support HTTP headers

```json
{
  "mcpServers": {
    "dokuly": {
      "url": "https://<your-dokuly-domain>/mcp/",
      "headers": {
        "Authorization": "Bearer <your-token>"
      }
    }
  }
}
```

### Claude Desktop

Claude Desktop connects through the `mcp-remote` bridge, which requires Node.js:

```json
{
  "mcpServers": {
    "dokuly": {
      "command": "npx",
      "args": [
        "mcp-remote",
        "https://<your-dokuly-domain>/mcp/",
        "--header",
        "Authorization:${DOKULY_MCP_TOKEN}"
      ],
      "env": {
        "DOKULY_MCP_TOKEN": "Bearer <your-token>"
      }
    }
  }
}
```

!!! note
    Connectors added in the claude.ai web app need OAuth sign-in, which Dokuly does not support yet.

---

## Tips

- Ask the assistant to run `whoami` first to confirm which account and scope it uses.
- Use a **read-only** token unless you want the assistant to make changes.
- Check an item's traceability log to see what the assistant changed.
