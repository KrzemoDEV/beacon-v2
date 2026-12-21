"""The commands that connect a machine's agents to the KB's own MCP server.

Beacon never calls that server (``BEACON_KB_MCP_URL``, silverbullet-mcp, say):
the Machines page hands the operator shell commands that add it to omp and
Claude Code. Its bearer token never passes through Beacon: the first command
reads it with ``op read`` from the 1Password reference
``BEACON_KB_MCP_TOKEN_REF`` into ``~/.config/<name>/token`` (mode 600), and
both clients run a header command that prints it when they connect, so no
client configuration file holds it either.

The URL, the name and the reference are checked at start (``config.py``):
none can hold a quote or ``$``, and the name (left unquoted) not even a space,
so the commands below cannot be turned into different ones.
"""

import json
from typing import Literal

from pydantic import BaseModel

from beacon.config import Settings

# Adds (or replaces) one server in omp's ~/.omp/agent/mcp.json and keeps the
# rest of the file. Double quotes only: the program is single-quoted.
_OMP_WRITER = (
    "import json,pathlib,sys; "
    'p=pathlib.Path.home()/".omp/agent/mcp.json"; '
    "d=json.loads(p.read_text()) if p.exists() else {}; "
    'd.setdefault("mcpServers",{})[sys.argv[1]]=json.loads(sys.argv[2]); '
    "p.parent.mkdir(parents=True,exist_ok=True); "
    'p.write_text(json.dumps(d,indent=2)+"\\n"); '
    "p.chmod(0o600)"
)


class McpCommand(BaseModel):
    # "token" is run once per machine, before either client's command.
    client: Literal["token", "omp", "claude-code"]
    label: str
    command: str


class KbMcpSetup(BaseModel):
    name: str
    url: str
    token_ref: str | None
    commands: list[McpCommand]


def kb_mcp_setup(settings: Settings) -> KbMcpSetup | None:
    """The commands, or None when no KB MCP server is configured."""
    url = settings.kb_mcp_url
    if url is None:
        return None
    name = settings.kb_mcp_name
    ref = settings.kb_mcp_token_ref
    omp: dict[str, object] = {"type": "http", "url": url}
    claude: dict[str, object] = {"type": "http", "url": url}
    commands = []
    if ref is not None:
        folder = f'"$HOME/.config/{name}"'
        token = f'"$HOME/.config/{name}/token"'
        commands.append(
            McpCommand(
                client="token",
                label="Token from 1Password (once per machine)",
                command=f"umask 077 && mkdir -p {folder} && op read '{ref}' > {token}",
            )
        )
        # omp runs a header value that starts with "!" and sends its output; a
        # missing token file fails the command, and omp then sends no header.
        read = f't=$(cat {token} 2>/dev/null) && [ -n "$t" ]'
        omp["headers"] = {"Authorization": f'!{read} && printf "Bearer %s" "$t"'}
        # Claude Code runs headersHelper and reads a JSON object of headers.
        claude["headersHelper"] = f'{read} && printf "{{\\"Authorization\\":\\"Bearer %s\\"}}" "$t"'
    commands.append(
        McpCommand(
            client="omp",
            label="omp",
            command=f"python3 -c '{_OMP_WRITER}' {name} '{json.dumps(omp)}'",
        )
    )
    commands.append(
        McpCommand(
            client="claude-code",
            label="Claude Code",
            command=(
                f"claude mcp remove --scope user {name} >/dev/null 2>&1; "
                f"claude mcp add-json --scope user {name} '{json.dumps(claude)}'"
            ),
        )
    )
    return KbMcpSetup(name=name, url=url, token_ref=ref, commands=commands)
