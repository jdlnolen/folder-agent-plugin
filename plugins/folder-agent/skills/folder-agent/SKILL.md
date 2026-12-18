---
name: folder-agent
description: Establish a project folder as an agent's durable context, scope substantive work to one task per chat, audit context drift, or prepare a verified handoff for a fresh chat. Use for project setup, context cleanup, and task transitions; skip isolated factual questions and trivial edits.
---

Keep the project understandable to a fresh model without its previous conversation.
Use the folder for durable knowledge and the chat for the current task.

## Folder Agent version check

Once per chat before using this skill, run the installed helper's `check-latest`
command, even if SessionStart already reported a check. It reads the executing
plugin's manifests and checks `jdlnolen/folder-agent-plugin` GitHub `main` using
authenticated `gh` or anonymous public GitHub requests. It pins the manifest
read to the reported upstream revision.
Show its actual check time, installed/upstream versions, revision, and status.
`current` means the manifest versions agree; it does not prove package integrity.

If versions differ, report them and update through the client's plugin manager
using the release repository marketplace. Recheck, review any changed Codex hook
definitions, and load the new skill in a fresh chat. If the result is `unknown`
or `invalid-install`, retry or repair the installation and report what remains
unverified. Never describe an unavailable check as current. Startup checks are
read-only and never install an update silently. Update commands are in the
repository README; keep the marketplace source at `jdlnolen/folder-agent-plugin`.

## Compound Engineering preflight

Before using **any** Compound Engineering workflow, including a nested review,
run the helper's `check-ce --client codex` or `--client claude` command. It checks
the official upstream `main` manifest at a pinned commit against the client's
installed version. Codex uses merged client configuration, one bounded marketplace query and official Git-blob checks of the installed cache; Claude uses its recorded install revision. A source marker does not prove installed bytes. Show the check's
actual timestamp, versions, and status. Never turn `unknown` into `current`.

If outdated, refresh the official marketplace and reinstall/update through the
client's plugin manager. Recheck and read the skill from the new installation;
already-loaded instructions do not update themselves. If the check cannot run,
resolve the missing access or report it before entering CE. The helper performs
read-only checks; it never upgrades software itself.

Use the available CE skills for substantive design, implementation, review, and
capturing verified learnings. Do not invent CE phases or treat this skill as a
replacement. Existing user authorization and instructions govern actions.

## Make the folder a specialist

1. Inspect existing project instructions, architecture, skills, and runbooks.
   Identify the folder's purpose and authority: engineering, operations, research,
   writing, or another concrete role. Keep incompatible roles in separate
   folders where that separation is useful; do not move files unprompted.
2. Keep AGENTS.md short. Put reusable conventions there and link detailed context
   in an explicit reading order. Keep CLAUDE.md as a pointer or preserve its
   existing instructions. Load only the context needed for the active task.
3. Initialize an authorized project with the helper below. It preserves existing
   instructions and adds a shared policy block. Review that block for conflicts
   with existing project instructions before relying on it. Customize the role
   and reading list from actual project evidence; do not generate empty manuals.
4. Validate a workflow through direct use before proposing unattended dispatch.
   A folder is context organization, not an access-control sandbox. Credentials,
   connectors, and external side effects still need their existing permissions.

## Work from a complete task brief

Before substantive work, write a concise JSON brief with `task_id`, `objective`,
`done_when`, `constraints`, `read_files`, and `work_files`. The last four are
lists of strings; `done_when` needs at least one observable outcome. Paths are
relative to the project. Use the real brief, not a transcript or an unfiltered
summary. Include relevant user decisions and permissions. Label assumptions
and unresolved questions in the brief's constraints. Ask only about missing
information that materially changes the work; continue independent work.

Read AGENTS.md, the configured reading list, then the selected task sources.
Recheck changeable facts against evidence. Previous model prose alone does not
verify a claim. Do not load the whole knowledge store or silently inherit
irrelevant preferences. Preserve higher-priority memory requirements; this
plugin does not change memory settings.

Start a task using the **actual host session ID** supplied by a lifecycle hook
or host metadata. If it is unavailable, use the brief and handoff workflow in
advisory mode and disclose that the Stop gate cannot bind to this chat. Do not
invent an ID and claim enforcement. Keep unrelated tasks out of an active chat.
Use the fresh-chat notice below when the user introduces a different substantive
task, a rejected assumption or error keeps returning despite correction, or
context has become unreliable enough that the next step cannot be trusted.
Checkpoint before compaction when feasible; compaction alone is not evidence
that a restart is needed. Routine follow-ups, status questions, and corrections
within the current task stay in this chat using `revise` as needed. Continue
already-authorized work unless a transition is warranted. Never create, fork,
message, or archive a chat merely because this skill recommends a fresh context;
use host tools only when the
user explicitly authorizes that action. A fork retains history and is not a
clean-context restart.

Use `revise` with the same task ID when the user corrects the current objective,
constraints, acceptance criteria, or file scope. It replaces the saved brief and
invalidates the checkpoint. Generate the next handoff from the corrected brief.
After `finish`, another task ID requires another actual host session ID.

## Tell the user when to start a new chat

When a transition is warranted, save a checkpoint report with `new_chat.reason`:

```json
"new_chat": {"reason": "The corrected assumption keeps being replaced by an earlier, rejected one."}
```

For the same task with clean context, omit `new_chat.brief`; the helper uses the
current corrected brief. For a different task, include a complete new brief in
`new_chat.brief` with that task's ID, objective, acceptance criteria, constraints,
and file scope. This records the next task without overwriting the current one.
Set the report's `next_step` for the new chat. Carry forward only relevant,
supported context; remove rejected assumptions before saving it.

Read the returned handoff and then display `new_chat.notice` in the visible
reply, including **Start a new chat now**, its concrete reason, and the entire
ready-to-paste prompt in a code block. A link alone or a hidden hook/tool message
does not satisfy this step. The prompt names the project, goal, saved handoff,
and next action. Each recommendation points to a separate saved snapshot that
later source-task checkpoints do not overwrite. The snapshot contains acceptance
criteria, constraints, selected files, verified evidence, and unresolved work;
a different task's brief is
labeled separately from the current task's history.

Hooks re-inject a pending notice. Stop permits a reply containing its headline,
reason, and complete prompt, or requests delivery once per turn when any is
missing, even if the source task was closed. A stale handoff or snapshot must
be refreshed before displaying its notice. A closed task with a pending notice
can still checkpoint to refresh or clear it, preserving its closed state and ID.
A normal checkpoint without `new_chat` clears the pending notice; use this or
`revise` for an active task if the user explicitly chooses to continue after a
recommendation. Reopen a closed task with `start` and the same task ID before
resuming substantive work. Do not silently clear a notice to evade delivery.
Keep answering routine follow-ups; do not treat the notice as permission to open
or message a chat. The user opens a fresh chat in the project and pastes the prompt.

There is no token-count timer or universal detector for semantic drift. The
agent identifies the transition; the helper and hooks make its notice and
handoff explicit. Without initialized project/session state, provide the same
visible notice and pasteable prompt in advisory mode and disclose the missing gate.

## Checkpoint and compound

At a task boundary, before compaction when feasible, and before ending a turn
with substantive file changes, write a report containing:

- `verified`: a list of objects with `claim` and concrete `evidence` text.
- `unresolved`: a list of uncertainties, failures, and incomplete checks.
- `next_step`: the next concrete action, or a precise completed-state statement.
- `lessons`: optional candidate reusable lessons, still subject to review.

Remove rejected assumptions instead of repeating them as instructions. The
helper carries forward the goal, acceptance criteria, constraints, selected
sources, evidence, and next step. Review the generated handoff for accuracy and
brevity. Evidence fields are assertions you must substantiate; validation only
checks their structure and file freshness. Promote supported, reusable lessons
through CE's compounding workflow into the relevant project documentation.
Do not promote every workaround, raw transcript, or stale result to a rule.

## Helper

Resolve `scripts/folder_agent.py` relative to this SKILL.md. Requires Python
3.11+, Git for whole-worktree freshness, and authenticated `gh` for CE checks.
Codex CE process supervision requires a POSIX-compatible environment (macOS, Linux or WSL); native Windows supervision returns unknown before launching the app-server. A 60-second preflight budget limits the time available for the component checks.
All commands emit JSON. Replace example paths and session IDs with actual ones.

```bash
python3 <helper> check-ce --client codex
python3 <helper> check-latest
python3 <helper> init <project> --role "Project-specific role" --read docs/architecture.md
python3 <helper> start <project> --session <host-session-id> --brief <brief.json>
python3 <helper> revise <project> --session <host-session-id> --brief <corrected-brief.json>
python3 <helper> checkpoint <project> --session <host-session-id> --report <report.json>
python3 <helper> audit <project> --session <host-session-id>
python3 <helper> finish <project> --session <host-session-id>
```

`finish` closes a checkpointed task's gate; it does not declare its objectives
achieved. Keep unresolved outcomes visible. In Git folders, the gate notices
staged, unstaged, deleted, and untracked non-ignored files. In other folders,
it watches only configured context and the brief's named files. Keep that list
complete. Directory scopes are hashed recursively, excluding Git internals;
discovered symlinks are hashed as links without reading external targets.
Ignored files outside named scopes, external systems, factual truth, and semantic task
changes require agent judgment and live verification. Parallel sessions have
separate records and handoffs; they share worktree freshness, so another
session's edits can invalidate a checkpoint. Use worktrees for concurrent writes.

Read [references/paradigms.md](references/paradigms.md) when explaining the
source rationale, diagnosing context failures, or discussing enforcement limits.
