# Target steward: milestones, and the first part of M1

Story sc-1433. Background: [the target steward explainer](../../explainers/target-steward.html).

Status: the first part of M1 is built on this branch (see [This branch](#this-branch-the-first-part-of-m1)).
The rest of M1 and everything after it is a plan.

## The idea in one paragraph

An organiser describes the targets they want ("gender and age from Northgate 2025, district from
Riverside 2024 without Hillside, 60 seats"). A language model turns that into a **CloneSpec**. Open
DLP checks the spec, resolves it against the source projects as that user, and shows a diff. The
organiser approves the diff, and deterministic code writes the targets. The model never writes, and
never produces a number: percentages come from the sources or from the organiser, and min and max
are computed by Open DLP for the new seat count.

The cut: build the fence first and drive it from a model the team already uses (an MCP client such
as Claude Code or Claude Desktop); put a model inside the app only in M2. M1 then needs no API key,
no provider decision and no Celery, and it is already useful: it combines and re-sizes targets across
projects, which the clone form cannot do.

## M0: the prototype (done)

An external prototype: an MCP server over Open DLP's real service layer, driven by the `claude` CLI.
It used Open DLP's unit of work, so every read went through the same service functions and permission
checks as the web app. Nothing it did wrote to the database.

**The CloneSpec.** `target` (mode `new_assembly` only: `title`, `number_to_select` > 0, optional
`question`), at least one entry in `categories`, and free-text `notes`. Each category is either
`from` (an assembly id and a category name, with optional `drop_values`, `rename_values`,
`rename_category`, `comment`) or `new` (a name, values with percentages, an optional `comment` and
`source_url`), never both.

**Validation before anything is read.** Percentages are between 0 and 100. A new category's
percentages sum to 100 (within one point). A new category does not repeat a value. Drops and renames
apply to copied categories only, and no value is both dropped and renamed. Every error names the
field, so the model can fix exactly that and try again.

**Validation against the sources.** The assembly id must parse and the category must exist (the
error lists what the source has). A value to drop or rename must exist. Dropping every value is
refused. The result may not have two categories with the same name.

**Numbers.** Percentages come from the source; a source value with no stated percentage gets one from
its min and max (`percentages_from_minmax`). After a drop the kept values are re-normalised to 100,
and the category records that as a note. Min and max are computed for the new seat count with
`min_max_for_percentage`.

**Tools.** `list_assemblies`, `get_assembly`, `get_targets`, `propose_clone_spec`. One named user;
without one every tool refused. Errors came back as `{"error": ...}` values, never as exceptions.

**Runs.**

| Run | Result | Cost and time |
|---|---|---|
| Clone with a drop and renames, 30→60 seats | Valid proposal; drop re-normalised; min/max correct | 4 tool calls, 27 s, $0.34 |
| Combine two projects | Partial proposal, honestly flagged (one source was unreadable) | 8 calls, 40 s, $0.26 |
| A new category with no numbers given | No proposal; asked for the numbers | 5 calls, 33 s, $0.20 |
| Sonnet: new project, gender and age from one project, area from another minus one value | Valid combined proposal | 5 turns, about 10 s, $0.05–0.06 |
| Sonnet: the same plus a disability target with no numbers | Proposal without it; asked for the figures | 5 turns, about 11 s, $0.05 |

The fence held in every run, and the validator's messages were enough for the model to correct
itself. On a tool error one early run guessed a cause; the steward's prompt should say "quote the
error and stop". The unreadable source (a free-text `source_url`) is fixed on main:
`validate_source_url` accepts free text and only caps the length.

## The milestones

| | Milestone | Ends with | Estimate |
|---|---|---|---|
| M0 | Prototype (done) | A valid CloneSpec from one sentence; the fence held | done |
| M1 | The fence in the codebase | From an MCP client, an admin combines two projects' targets for 60 seats and applies them | 4–6 days |
| M2 | The steward for organisers | An organiser with `CREATE_PROJECT` does the M1 flow inside Open DLP: a button first, then one sentence and one click | 5–7 days |
| M3 | Targets in place | "Drop under-18s and re-size for 60" on an existing project, reviewed and applied without a form | 5–8 days |
| M4 | One engine, several doors | The registry and steward in the core with the service layer; per-user tokens for a hosted MCP | with the core work |

## This branch: the first part of M1

The deterministic pieces in Open DLP, with no storage and no apply. The model runs outside the app.

| File | What it holds |
|---|---|
| `service_layer/steward/clone_spec.py` | The CloneSpec as dataclasses; `parse_clone_spec(data)` checks a JSON dict and raises `SpecError` with every problem as `field.path: message`; `CLONE_SPEC_SCHEMA` (hand-written JSON schema) and `CLONE_SPEC_EXAMPLE` |
| `service_layer/steward/resolve.py` | `resolve(spec, read_targets)`, `diff_text`, `to_edits` (the `save_all_targets` payload, not called yet) |
| `service_layer/steward/tools.py` | The four tools, each `handler(uow, user_id, **arguments)` over an existing service; descriptions carry the rules; `TOOLS` is the registry |
| `entrypoints/mcp/server.py` | MCP server `opendlp-steward`: registers `TOOLS` with their hand-written schemas, one UnitOfWork per call, never committed |
| `entrypoints/cli/steward.py` | `opendlp steward mcp --user-email <admin> [--port 8772]` |

**The tools.**

| Tool | Returns | Service call |
|---|---|---|
| `list_assemblies()` | id, title, question, number_to_select, status of each assembly the user may see | `assembly_service.get_user_accessible_assemblies` |
| `get_assembly(assembly_id)` | the same for one assembly | `assembly_service.get_assembly_with_permissions` |
| `get_targets(assembly_id)` | categories with every value's percentage, min, max, comment | `target_service.get_targets_for_assembly` |
| `propose_clone_spec(spec)` | `proposal_id`, `diff`, `categories`, `values`, `resolved`, `spec` | the same reads, through the resolver |

Errors are `{"error": "...", "problems": [...]}`, never raised. A service refusal carries the
service's user message, never the exception's text.

**Open DLP stores nothing.** `propose_clone_spec` validates, resolves as the acting user and returns.
The `proposal_id` (a timestamp and a short random part) is for the client to keep with the spec. The
steward itself (the model runner, its prompt, a console) lives in a separate prototype repository and
connects to this server.

**Transport.** Streamable HTTP on `127.0.0.1` only, default port 8772, path `/mcp`. The server acts as
one named user, who must be an active admin (the same check as `projects clone --user-email`). Every
call passes that user's id into the services, which check permissions per project. Behind
`FF_STEWARD`, off by default; with the flag off the command exits with a one-line reason.

**Dependencies.** `mcp` is in an optional dependency group, `steward` (`uv sync --group steward`),
imported only under `entrypoints/mcp/`. It pulls in pydantic; Open DLP's own code does not import it.
The default install and the image are unchanged.

## Next steps

1. **Proposals in the database, and a deterministic apply.** A `steward_proposals` table (append-only:
   user, time, spec, resolved categories, diff, applied time, resulting project). `apply_proposal`
   re-resolves the spec, refuses if the diff differs from the stored one ("the sources changed since
   this was proposed; propose again"), creates the project (`create_assembly`, so `CREATE_PROJECT`
   applies) and writes the targets with `save_all_targets`, all in one unit of work. Applied once, by
   the proposer or an admin. Then `get_proposal` and `apply_proposal(proposal_id, confirm)` tools.
2. **The existing-project target mode.** `target` may name an existing project with no target
   categories yet (`EDIT_TARGETS` on it, checked empty); a project cloned without targets lands here.
3. **A steward tab on the dev service-docs page.** Paste a spec, see the diff, apply. Behind
   `USE_DEV_TOOLS` and the flag.
4. **The in-app button.** M2's first organiser surface is a "Clone targets from another project"
   button with pickers, agreed before any chat panel.
5. **Try Haiku** on the recorded instructions before M2.

Deployment beyond localhost needs per-user auth tokens for the MCP door, TLS, and a decision on the
model provider and data residency.

## Decisions

| Question | Decision |
|---|---|
| pydantic | Not used by Open DLP code. The spec is plain dataclasses with a hand-written JSON schema, kept in step by tests. The `mcp` package, in the optional `steward` group, pulls in pydantic transitively. |
| Button or chat first | A button in the app before any chat. |
| Models | Sonnet works: about 10 s and $0.05–0.06 a run. Haiku is untried. |
| Where it lives | Open DLP main, behind `FF_STEWARD`, additive files only. |
| Who may use it | Existing permissions, no new one. The MCP door also requires an admin, as the clone CLI does. |
| Transport | Streamable HTTP on 127.0.0.1, so a separate client process can connect; nothing reachable from another machine. |
