# Source rationale and enforcement boundaries

Read on 2026-10-24 through a browser. No full article text is bundled.

[Mike Taylor, Context Engineering Is Knowing When to Start Over](https://every.to/also-true-for-humans/why-i-start-a-new-thread-in-claude-every-time)
(published October 16, updated October 24, 2026) recommends distinct chats for
distinct tasks, selected local context, a complete initial brief, and a curated
handoff when restarting. Its seven failure categories guide diagnosis:

| Failure | Response in this plugin |
| --- | --- |
| Distraction | Carry only task-relevant examples. |
| Confusion | Load selected sources and scoped preferences. |
| Neglect | Put the goal and acceptance criteria in the brief. |
| Drift | Recheck the objective and constraints at checkpoints. |
| Clash | Rebuild the brief from the corrected requirements. |
| Poisoning | Exclude rejected claims; require evidence for retained claims. |
| Underspecification | Include the missing constraints before execution. |

These are workflow recommendations, not a claim that every modern model fails
at a particular rate. The plugin does not adopt the article's preference for
disabling product memory or its empirical examples as universal requirements.

[Kieran Klaassen, The Folder Is the Agent](https://every.to/source-code/the-folder-is-the-agent)
(published April 13, updated October 8, 2026) treats a model's project folder,
instructions, skills, and accumulated operational knowledge as its specialization.
It describes a reading order, distinct engineering and operations folders,
file-based coordination, and validating a workflow before orchestrating it.
This plugin implements the context and handoff layer. It supplies no dispatcher,
scheduler, agent swarm, production credential store, or implicit external authority.

Folder Agent adds the Compound Engineering freshness check as a workflow policy.

## What is enforced

- Trusted SessionStart and UserPromptSubmit hooks supply the context policy.
- PreToolUse checks explicit CE Skill calls and recognizable CE SKILL.md reads.
  It denies those entry points if the live upstream check is stale or unknown.
- In initialized folders with a task bound to the real session ID, Stop asks
  once per turn for a missing or stale checkpoint. It releases its continuation
  on `stop_hook_active` to avoid a runaway loop.
- The CLI checks project-relative paths, preserves existing instructions,
  separates sessions, and rejects empty evidence for claims marked verified.

No plugin can reliably infer every task transition or prove a written claim.
Direct model knowledge of CE, aliased or differently named entry points, hook
errors/timeouts, disabled or untrusted hooks, and unsupported host tool paths can
bypass the mechanical checks. The standing instruction and skill cover these
cases at the instruction level. Upstream and installation revision metadata are
checked; this is not a cryptographic audit of every installed plugin file.

Codex requires explicit trust of each new or changed non-managed hook before it
runs. Installation alone does not establish active enforcement. See the official
[hook documentation](https://learn.chatgpt.com/docs/hooks) and
[plugin packaging documentation](https://developers.openai.com/plugins/build/plugins).
