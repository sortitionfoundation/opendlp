# Target Steward

The target steward lets a language model help build a new project's targets from existing ones:
copy categories from several projects, drop or rename values, re-size for a new seat count, or add a
category from numbers the organiser gives. Open DLP's part is a set of tools an MCP client can call.

**The rule: the model proposes, Open DLP validates and computes, nothing is written.**

- The model reads targets and proposes a CloneSpec. It never writes a target.
- Every percentage comes from a source project or from the organiser. Min and max are always computed
  by Open DLP (`min_max_for_percentage`) for the new seat count.
- Every read runs as one named user, through the same service functions and permission checks as the
  web app.
- `propose_clone_spec` stores nothing. Persisting proposals and applying them are later steps - see
  [the plan](agent/1433-target-steward/plan.md).

## Running the server locally

It is behind the `steward` feature flag and needs the optional `steward` dependency group, which holds
the `mcp` package:

```bash
uv sync --group steward
FF_STEWARD=true uv run opendlp steward mcp --user-email admin@example.com
# serves http://127.0.0.1:8772/mcp; --port to change the port
```

`--user-email` must name an active admin, as for `projects clone`. The server listens on 127.0.0.1
only, with no authentication of its own: anyone on the machine who can reach the port acts as that
admin. Do not run it on a shared machine, and do not expose the port.

An MCP client connects to it as a streamable HTTP server, for example in a `.mcp.json`:

```json
{
  "mcpServers": {
    "opendlp-steward": { "type": "http", "url": "http://127.0.0.1:8772/mcp" }
  }
}
```

## The tools

| Tool | What it does | Service call |
|---|---|---|
| `list_assemblies()` | The assemblies the user may see: id, title, question, number_to_select, status | `assembly_service.get_user_accessible_assemblies` |
| `get_assembly(assembly_id)` | One assembly, if the user may view it | `assembly_service.get_assembly_with_permissions` |
| `get_targets(assembly_id)` | Its categories, and each value's percentage, min, max and comment | `target_service.get_targets_for_assembly` |
| `propose_clone_spec(spec)` | Checks a CloneSpec, resolves it as the user, returns the diff | the same reads, through the resolver |

An error is returned, never raised: `{"error": "...", "problems": ["field.path: message", ...]}`. A
spec is checked whole, so `problems` lists everything to fix at once.

The tools and their JSON schemas are in `service_layer/steward/tools.py`; the server in
`entrypoints/mcp/server.py` only registers them. The guidance for a model (read before proposing,
never invent a number, never compute min and max) is in the tool descriptions, so any client gets it.

## The CloneSpec

```json
{
  "target": { "mode": "new_assembly", "title": "Riverside 2027", "number_to_select": 60 },
  "categories": [
    { "from": { "assembly_id": "<id>", "category": "Age" },
      "drop_values": ["16-17"], "rename_values": { "65+": "65 and over" } },
    { "from": { "assembly_id": "<another id>", "category": "District" },
      "drop_values": ["Hillside"], "comment": "Hillside is outside the new area." },
    { "new": { "name": "Housing tenure",
               "values": [ { "value": "Owner", "percentage": 62 },
                           { "value": "Renter", "percentage": 38 } ] } }
  ],
  "notes": "16-17 dropped: the new assembly is 18+."
}
```

- Each category is `from` (copy) or `new` (create), never both.
- A copied category keeps the source's percentages. With no stated percentages they are derived from
  min and max. After a drop the remaining values are scaled back to 100, and the diff says so.
- A new category's percentages must sum to 100, within one point.
- The result may not hold two categories with the same name; `rename_category` resolves a clash.

The parser, `parse_clone_spec`, is plain Python (`service_layer/steward/clone_spec.py`). Open DLP's
own code does not use pydantic; the hand-written schema and the parser are kept in step by
`tests/unit/test_steward_clone_spec.py`.
