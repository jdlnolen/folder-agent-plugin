# Folder Agent

A local Codex and Claude Code plugin for focused task context, durable project
knowledge, and fresh-chat handoffs. Includes a live Compound Engineering
version and revision check before supported CE entry points.

The design is based on the two Every articles listed in the skill's
[source rationale](plugins/folder-agent/skills/folder-agent/references/paradigms.md).
It uses instructions for context decisions and lifecycle hooks for checks that
can be made mechanically. It does not create chats, run background agents, or
change memory settings.

## Install

Requires Python 3.11+ and Git. The Codex CE process supervisor requires a POSIX-compatible host, such as macOS or Linux (including WSL). Native Windows supervision is unsupported. Authenticated GitHub CLI (`gh`) is required for the Compound Engineering check. The Folder Agent version check also supports anonymous public GitHub requests.

```bash
codex plugin marketplace add jdlnolen/folder-agent-plugin --ref main
codex plugin add folder-agent@jdlnolen-folder-agent

claude plugin marketplace add jdlnolen/folder-agent-plugin
claude plugin install folder-agent@jdlnolen-folder-agent
```

The source is [jdlnolen/folder-agent-plugin repository](https://github.com/jdlnolen/folder-agent-plugin).
Both clients must use its Git marketplace rather than a local directory.
Existing local marketplace registrations need replacement through the client's
marketplace manager before reinstalling the plugin.

Open a new session to load the installation. In Codex, review and trust the
plugin's hooks through `/hooks` in the CLI before relying on enforcement.
The host records trust against the exact hook definition; updates need review
again. See [Codex hooks](https://learn.chatgpt.com/docs/hooks).

Invoke `$folder-agent:folder-agent` in Codex or `/folder-agent:folder-agent` in Claude Code.
Normal automatic skill discovery is also enabled. The portable plugin has a
root manifest plus Codex and Claude compatibility manifests. Hook-based plugins
are intended for manual desktop installation, per the official
[packaging rules](https://developers.openai.com/plugins/build/plugins).

## Try it

Each SessionStart hook checks Folder Agent's installed manifest versions against
GitHub `main` and includes the check time, upstream revision, and result
in the model's context. This runs outside initialized projects too. Checks report
`current`, `outdated` (any version difference), `unknown`, or `invalid-install`.
They never install an update. Before using the skill, run its `check-latest`
command once per chat as a fallback, even when the startup hook ran.

To update after reporting a version difference:

```bash
codex plugin marketplace upgrade jdlnolen-folder-agent
codex plugin add folder-agent@jdlnolen-folder-agent

claude plugin marketplace update jdlnolen-folder-agent
claude plugin update folder-agent@jdlnolen-folder-agent
```

Recheck with the newly installed helper, review changed Codex hook definitions,
and start a fresh chat. A failed network or access check remains `unknown`.
`current` compares manifest versions; package integrity is verified separately.

Use the installed skill to set up a real project. The helper appends a small
policy to AGENTS.md, adds a CLAUDE.md pointer, and records the role and reading
order in `.folder-agent/config.json`. Existing instructions are preserved.

```json
{
  "task_id": "fix-export",
  "objective": "Export every selected row",
  "done_when": ["The three-row fixture exports three rows"],
  "constraints": ["Keep customer data out of test fixtures"],
  "read_files": ["docs/architecture.md"],
  "work_files": ["src/export.py"]
}
```

Start the brief with the current host session ID. At a checkpoint, give the
helper a report like this:

```json
{
  "verified": [{"claim": "All fixture rows export", "evidence": "export test: 3/3 rows"}],
  "unresolved": ["Production behavior has not been checked"],
  "next_step": "Review production behavior using an authorized fixture"
}
```

The generated Markdown handoff lives in `.folder-agent/handoffs/`. Session
bookkeeping is local and ignored by Git. Review handoffs before committing
them, as they may contain private project information.

Use the helper's `revise` command to replace a corrected brief for the same
active task. It invalidates the previous checkpoint. A different task ID needs
a fresh chat's actual session ID, even after the old task is closed.

## When to start a new chat

Folder Agent tells you **Start a new chat now**, explains why, and provides a
code block you can paste into a fresh chat in the same project. It recommends
this when you switch to a different substantive task, corrected errors keep
returning, or the current context has become unreliable. Routine follow-ups
and corrections within the current task stay in the same chat.

The agent first saves a checked handoff snapshot, then displays the notice and
prompt.
The prompt includes the project, goal, handoff path, and next step. The file
holds the constraints, acceptance criteria, relevant files, verified evidence,
and unfinished work. Later checkpoints in the original chat leave that snapshot
intact, so a copied prompt keeps pointing to its original task context.

To request the notice through the helper, add this to a checkpoint report:

```json
"new_chat": {"reason": "The corrected assumption keeps returning in this chat."}
```

For a different task, also supply a complete `new_chat.brief` using the brief
schema above and set `next_step` to that task's first action. The helper preserves
the source task and labels the new brief separately. It returns `new_chat.notice`
and `new_chat.prompt`, saves them in the handoff, and keeps the notice pending
in the current session. Both clients' prompt and Stop hooks request its visible
delivery; Stop accepts a reply that already includes the headline, reason, and
complete prompt. Stale handoffs or snapshots must be refreshed first. Closed
tasks with a pending notice can refresh or clear it without changing task identity.
A normal checkpoint without `new_chat`, or a same-task `revise`, clears the
pending notice when you choose
to continue. The Stop repair limit remains one continuation per turn.

The agent still judges semantic drift; there is no token-count alarm. The plugin
does not open chats automatically. Without an initialized folder and actual
session ID, the notice is advisory and the agent must say the gate is unavailable.

Stop enforcement applies only to initialized folders with an active task bound
to the actual chat session. Git checks include non-ignored worktree changes;
other folders watch named context and work files. Directory scopes are hashed
recursively; Git internals are excluded and discovered symlinks are hashed as
links. Semantic task changes,
ignored files, external systems, and evidence accuracy remain agent responsibilities.
The gate permits only one automatic continuation per turn.

For Codex, the CE checker reads effective client configuration through the bounded `config/read` protocol, including project and managed layers. It requires one enabled CE registration, queries only its official marketplace, and compares the versioned installed cache against the pinned official Git blobs. The source checkout or install marker alone cannot establish freshness. Configuration and inventory each have at most 15 seconds; GitHub calls each have at most 8 seconds and pin github.com. A 60-second aggregate preflight budget limits the remaining time for each operation and traversal, with a 75-second host hook timeout for cleanup and response delivery. Modified, missing or extra active files do not pass (only ordinary .pyc bytecode directly inside __pycache__ is excluded); unsupported state remains unknown.

For Claude, the CE checker compares the installed manifest version and recorded revision
with the official upstream `main` commit and manifest. It returns `current`,
`outdated`, or `unknown`, and makes no installation changes. Run it again after
each upgrade and load the current skill instructions.

## Verify

```bash
python3 -m unittest discover -s tests -v
claude plugin validate --strict plugins/folder-agent
claude plugin validate --strict .
```

The tests exercise real CLI operations, checkpoint invalidation, Git changes,
path boundaries, session separation, and CE entry/freshness decisions. They
do not establish that a desktop host has trusted and executed the hooks.
