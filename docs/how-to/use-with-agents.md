# Use Braidworks from an AI agent (MCP)

Braidworks can run as an [MCP](https://modelcontextprotocol.io) server, so an agent such
as Claude can look fields up through it. The agent gets the same answers you do,
including what makes them safe to use: each row's status, which fields are missing and
why, how many items a list really has, and the references to cite.

## Install and connect

The server needs the `mcp` extra:

<!-- run: skip: waits for an agent; the MCP server has its own tests -->
```bash
pip install "braidworks[mcp]"
braidworks mcp            # runs on stdio; your MCP client starts it
```

Most clients take the command to start. For Claude Code:

<!-- run: skip: needs Claude Code -->
```bash
claude mcp add braidworks -- braidworks mcp
```

For Claude Desktop and other clients that read a JSON config:

```json
{
  "mcpServers": {
    "braidworks": { "command": "braidworks", "args": ["mcp"] }
  }
}
```

`--only ncbi,uniprot` limits the server to some sources, and `--backend local_only`
keeps it to local data (see [choose sources](choose-sources.md)).

## The tools

| Tool | What it does |
|---|---|
| `get` | Looks up `want` fields for a list of `inputs` of type `have`. Returns one row per input with its status, values (identifiers as CURIEs), missing fields and why, list sizes, items needing review with their candidates, errors grouped by message, and references. At most `max_rows` rows (default 100); `truncated` says when there are more. |
| `find` | Finds field types by name or meaning, with the sources that provide them and the inputs they can be reached from. |
| `path` | Shows the route from `have` to `want`, step by step, without fetching anything. |
| `sources` | Lists the installed sources with their version and whether they are ready, and the published sources that can be added, each with the `braidworks sources add` command a person runs. The server never installs anything itself. |

A request Braidworks cannot plan, such as an input type nothing accepts, comes back as a
tool error with the same message the command line gives.

## What the agent is told

The server tells the agent to read each row's status before using its values: only
`resolved` rows are answers, `review` rows matched several candidates and must not be
treated as matched, and an empty field with a reason means the source had nothing,
which is not a failure. Each `get` answer repeats this under `how_to_read`.

Choosing among review candidates is not offered through MCP yet; use Python
(`result.review`) or the browser for that.
