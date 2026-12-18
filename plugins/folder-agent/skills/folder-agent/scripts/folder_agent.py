#!/usr/bin/env python3
"""Local folder context, task handoffs, and Compound Engineering preflight."""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import time
import subprocess
import sys
import tempfile
import tomllib
import uuid
from urllib.request import Request, urlopen

CE_CHECK_BUDGET = 60

MARKER = "<!-- folder-agent:start -->"
RULE = """Use one focused task per chat. Read AGENTS.md, .folder-agent/config.json,
then only the task's relevant context. Keep verified knowledge in project files.
Before every Compound Engineering workflow, run the folder-agent helper's
check-ce command for this client; report the versions, revision, and check time.
If stale, update through the client plugin manager and reload the current skill.
If the check is unavailable, say unknown and resolve it before using CE.
Save an evidence-backed checkpoint before ending substantive work. For a different
substantive task, recurring rejected assumptions, or unreliable context, checkpoint
with new_chat.reason and show its entire notice: "Start a new chat now", the reason,
and the ready-to-paste prompt. Use new_chat.brief for a different task's objective.
Routine follow-ups stay in this chat. Create or message another chat only when
the user explicitly requests it.
"""


def stamp():
    return datetime.now(timezone.utc).isoformat()


def read_json(path):
    return json.loads(Path(path).read_text())


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        json.dump(data, out, indent=2)
        out.write("\n")
        temp = out.name
    os.replace(temp, path)


def inside(root, relative):
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError("Expected a nonempty project-relative path")
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or path == root or ".git" in path.relative_to(root).parts:
        raise ValueError(f"Path leaves project or touches Git internals: {relative}")
    return path


def strings(value, name, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(f"{name} must be a list" + (" with at least one entry" if nonempty else ""))
    if any(not isinstance(x, str) or not x.strip() for x in value):
        raise ValueError(f"{name} contains an empty or non-text entry")
    return value


def text_value(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be nonempty text")
    return value


def config(root):
    data = read_json(inside(root, ".folder-agent/config.json"))
    if data.get("schema") != 1:
        raise ValueError("Unsupported folder-agent config schema")
    text_value(data.get("role"), "role")
    for name in strings(data.get("read_order"), "read_order", True):
        if not inside(root, name).is_file():
            raise ValueError(f"Missing context file: {name}")
    return data


def session_path(root, session):
    key = hashlib.sha256(text_value(session, "session").encode()).hexdigest()[:24]
    return inside(root, f".folder-agent/sessions/{key}.json")


def init(root, role, read_order):
    text_value(role, "role")
    paths = list(dict.fromkeys(["AGENTS.md", *read_order]))
    for name in paths:
        path = inside(root, name)
        if name != "AGENTS.md" and not path.is_file():
            raise ValueError(f"Missing context file: {name}")
    cfg = inside(root, ".folder-agent/config.json")
    desired = {"schema": 1, "role": role, "read_order": paths}
    if cfg.exists() and read_json(cfg) != desired:
        raise ValueError("Config exists with different settings; edit it deliberately instead")
    agents = inside(root, "AGENTS.md")
    old = agents.read_text() if agents.exists() else ""
    if MARKER not in old:
        agents.write_text(old.rstrip() + "\n\n" + MARKER + "\n" + RULE + "<!-- folder-agent:end -->\n")
    claude = inside(root, "CLAUDE.md")
    old = claude.read_text() if claude.exists() else ""
    if MARKER not in old:
        claude.write_text(old.rstrip() + f"\n\n{MARKER}\nRead AGENTS.md for the shared project instructions.\n<!-- folder-agent:end -->\n")
    ignore = inside(root, ".folder-agent/.gitignore")
    old = ignore.read_text() if ignore.exists() else ""
    ignore.parent.mkdir(parents=True, exist_ok=True)
    if "/sessions/" not in old.splitlines():
        ignore.write_text(old.rstrip() + "\n/sessions/\n")
    save_json(cfg, desired)
    return {"root": str(root), "config": str(cfg)}


def validate_brief(root, brief):
    config(root)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", brief.get("task_id", "")):
        raise ValueError("task_id must be a short lowercase slug")
    text_value(brief.get("objective"), "objective")
    for key in ("done_when", "constraints", "read_files", "work_files"):
        strings(brief.get(key), key, key == "done_when")
    for name in brief["read_files"] + brief["work_files"]:
        inside(root, name)
    for name in brief["read_files"]:
        if not inside(root, name).is_file():
            raise ValueError(f"Missing task context: {name}")


def start(root, session, brief):
    validate_brief(root, brief)
    path = session_path(root, session)
    if path.exists():
        previous = read_json(path)
        if not previous.get("closed"):
            raise ValueError("This session already has a task; use revise for corrected requirements")
        if previous["brief"]["task_id"] != brief["task_id"]:
            raise ValueError("A distinct task requires a fresh chat and its actual session ID")
    handoff = f".folder-agent/handoffs/{brief['task_id']}-{path.stem}.md"
    state = {"schema": 1, "session": session, "brief": brief, "started_at": stamp(),
             "handoff": handoff, "checkpoint": None, "closed": False}
    save_json(path, state)
    return {"state": str(path), "handoff": str(inside(root, handoff))}


def revise(root, session, brief):
    validate_brief(root, brief)
    path = session_path(root, session)
    state = read_json(path)
    if state.get("closed") or state["brief"]["task_id"] != brief["task_id"]:
        raise ValueError("Revise applies to the same active task; use a fresh chat for another task")
    state["brief"] = brief
    state["checkpoint"] = None
    state.pop("new_chat", None)
    save_json(path, state)
    return {"state": str(path), "checkpoint_required": True}


def digest(path):
    if path.is_symlink():
        return hashlib.sha256(b"symlink\0" + os.fsencode(os.readlink(path))).hexdigest()
    if not path.exists():
        return "missing"
    if path.is_dir():
        entries = {p.name: digest(p) for p in sorted(path.iterdir()) if p.name != ".git"}
        return hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    if not path.is_file():
        raise ValueError(f"Expected a file: {path}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def command(args, cwd=None, timeout=8):
    result = subprocess.run(args, cwd=cwd, capture_output=True, timeout=timeout)
    if result.returncode:
        raise ValueError(f"Command failed: {args[0]} {args[1]} (exit {result.returncode})")
    return result.stdout


def fingerprint(root, state):
    cfg = config(root)
    paths = set(cfg["read_order"] + state["brief"]["read_files"] + state["brief"]["work_files"])
    paths.add(".folder-agent/config.json")
    changed_paths = set()
    try:
        command(["git", "rev-parse", "--show-toplevel"], root)
    except (ValueError, FileNotFoundError):
        index = []
    else:
        index = command(["git", "ls-files", "--stage", "-z", "--", "."], root).decode().split("\0")
        changed = command(["git", "ls-files", "--modified", "--others", "--exclude-standard", "-z", "--", "."], root)
        changed_paths.update(changed.decode().split("\0"))
    def runtime(name):
        return name.startswith((".folder-agent/sessions/", ".folder-agent/handoffs/"))
    entries = {name: digest(inside(root, name)) for name in sorted(paths) if name and not runtime(name)}
    for name in sorted(changed_paths - paths):
        if name and not runtime(name):
            path = root / name
            if path.is_symlink() and path.parent.resolve().is_relative_to(root):
                entries[name] = digest(path)
            else:
                entries[name] = digest(inside(root, name))
    entries["__index__"] = [line for line in index if line and not runtime(line.split("\t", 1)[-1])]
    return hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()


def new_chat_notice(root, state, report):
    request = report.get("new_chat")
    if request is None:
        return None
    reason = text_value(request.get("reason"), "new_chat.reason")
    brief = request.get("brief", state["brief"])
    validate_brief(root, brief)
    snapshot = f".folder-agent/handoffs/{brief['task_id']}-new-chat-{uuid.uuid4().hex}.md"
    prompt = (f"Work in {root}. Goal: {brief['objective']}\n"
              f"Read AGENTS.md, .folder-agent/config.json, and {inside(root, snapshot)}.\n"
              "If the handoff has a Next task brief, use it as the task scope; the source task is history.\n"
              "Use the handoff's evidence, constraints, and unresolved work; recheck facts that can change.\n"
              f"Next step: {report['next_step']}")
    fence = "`" * max(3, 1 + max((len(x) for x in re.findall(r"`+", prompt)), default=0))
    notice = (f"Start a new chat now\n\nReason: {reason}\n\n"
              f"Open a new chat in this project and paste:\n\n{fence}text\n{prompt}\n{fence}")
    return {"reason": reason, "prompt": prompt, "notice": notice, "brief": brief, "snapshot": snapshot}


def checkpoint(root, session, report):
    path = session_path(root, session)
    state = read_json(path)
    if state.get("closed") and not state.get("new_chat"):
        raise ValueError("Task is closed")
    strings(report.get("unresolved"), "unresolved")
    strings(report.get("lessons", []), "lessons")
    text_value(report.get("next_step"), "next_step")
    if not isinstance(report.get("verified"), list):
        raise ValueError("verified must be a list of claim/evidence pairs")
    for item in report["verified"]:
        text_value(item.get("claim"), "verified.claim")
        text_value(item.get("evidence"), "verified.evidence")
    transition = new_chat_notice(root, state, report)
    brief = state["brief"]
    rows = [f"# {brief['task_id']}", "", f"Updated: {stamp()}", f"Project: {root}",
            "", "## Objective", "", brief["objective"]]
    for title, items in [("Done when", brief["done_when"]), ("Constraints", brief["constraints"]),
                         ("Work files", brief["work_files"]),
                         ("Read next", list(dict.fromkeys(config(root)["read_order"] + brief["read_files"]))),
                         ("Verified", [f"{x['claim']} (evidence: {x['evidence']})" for x in report["verified"]]),
                         ("Unresolved", report["unresolved"]), ("Candidate lessons for review", report.get("lessons", []))]:
        rows += ["", f"## {title}", "", *[f"- {x}" for x in items]]
    if transition:
        if transition["brief"] != brief:
            rows += ["", "## Next task brief", "", json.dumps(transition["brief"], indent=2)]
        rows += ["", "## Fresh-chat notice", "", transition["notice"], ""]
    else:
        rows += ["", "## Fresh-chat brief", "", f"Work in {root}. Goal: {brief['objective']}",
             f"Read AGENTS.md, .folder-agent/config.json, and {state['handoff']}.",
             "Recheck evidence that can change. Preserve the constraints and unresolved items above.",
             f"Next step: {report['next_step']}", ""]
    handoff = inside(root, state["handoff"])
    handoff.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(rows)
    if transition:
        with inside(root, transition["snapshot"]).open("x") as out:
            out.write(content)
    handoff.write_text(content)
    state["checkpoint"] = {"tree": fingerprint(root, state), "handoff": digest(handoff), "at": stamp(),
                           "snapshot": digest(inside(root, transition["snapshot"])) if transition else None}
    state["new_chat"] = transition
    save_json(path, state)
    result = {"handoff": str(handoff), "checkpoint": state["checkpoint"]["at"]}
    if transition:
        result["new_chat"] = transition
    return result


def stale(root, state):
    saved = state.get("checkpoint")
    transition = state.get("new_chat")
    return (not saved or saved["tree"] != fingerprint(root, state)
            or saved["handoff"] != digest(inside(root, state["handoff"]))
            or bool(transition and saved.get("snapshot") != digest(inside(root, transition["snapshot"]))))


def judge_freshness(installed, revision, upstream, upstream_revision):
    if not all((installed, revision, upstream, upstream_revision)):
        return "unknown"
    return "current" if installed == upstream and revision == upstream_revision else "outdated"


def plugin_version(data):
    if not isinstance(data, dict) or data.get("name") != "folder-agent":
        raise ValueError("Unexpected plugin identity")
    version = data.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)?", version):
        raise ValueError("Invalid plugin version")
    return version


def public_github(path):
    """Read public release metadata without GitHub credentials."""
    request = Request("https://api.github.com/" + path,
                      headers={"Accept": "application/vnd.github+json",
                               "User-Agent": "folder-agent"})
    with urlopen(request, timeout=4) as response:
        return json.load(response)


def check_latest(plugin_root=None):
    root = Path(plugin_root) if plugin_root is not None else Path(__file__).resolve().parents[3]
    result = {"plugin": "folder-agent", "repository": "jdlnolen/folder-agent-plugin", "branch": "main",
              "checked_at": stamp(), "status": "invalid-install"}
    try:
        versions = [plugin_version(read_json(root / name)) for name in
                    ("plugin.json", ".codex-plugin/plugin.json", ".claude-plugin/plugin.json")]
        if len(set(versions)) != 1:
            raise ValueError("Installed manifests disagree")
        result.update(installed_version=versions[0], status="unknown")
        repo = "repos/jdlnolen/folder-agent-plugin"
        try:
            revision = command(["gh", "api", f"{repo}/commits/main",
                                "--hostname", "github.com", "--jq", ".sha"]).decode().strip()
            anonymous = False
        except (OSError, ValueError, subprocess.TimeoutExpired):
            revision = public_github(f"{repo}/commits/main")["sha"]
            anonymous = True
        if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise ValueError("Invalid upstream revision")
        path = f"{repo}/contents/plugins/folder-agent/plugin.json?ref={revision}"
        if anonymous:
            encoded = public_github(path)["content"]
        else:
            encoded = command(["gh", "api", path, "--hostname", "github.com", "--jq", ".content"])
        version = plugin_version(json.loads(base64.b64decode(encoded)))
        result.update(upstream_version=version, upstream_revision=revision,
                      status="current" if version == versions[0] else "outdated")
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        result["error"] = str(error)
    return result


class PreflightTimeout(TimeoutError):
    """The complete Compound Engineering check ran out of time."""


def remaining_time(deadline, cap):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise PreflightTimeout("Compound Engineering preflight exceeded its total time budget")
    return min(remaining, cap)


def read_codex_config(deadline):
    """Read merged client state, including project and managed configuration layers."""
    if os.name != "posix":
        raise OSError("Codex Compound Engineering checks require a POSIX-compatible host")
    # Leave four seconds for the two bounded process-group cleanup waits.
    config_deadline = time.monotonic() + remaining_time(deadline - 4, 15)
    process = subprocess.Popen(["codex", "app-server", "--stdio"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               start_new_session=True)
    buffer = b""
    def send(value):
        process.stdin.write(json.dumps(value).encode() + b"\n")
        process.stdin.flush()
    def receive(wanted):
        nonlocal buffer
        while time.monotonic() < config_deadline:
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                value = json.loads(line)
                if value.get("id") == wanted:
                    if "error" in value or "result" not in value:
                        raise ValueError("Codex configuration API is unavailable")
                    return value["result"]
            ready, _, _ = select.select([process.stdout], [], [], max(0, config_deadline - time.monotonic()))
            if ready:
                block = os.read(process.stdout.fileno(), 65536)
                if not block:
                    raise ValueError("Codex configuration API closed before receipt")
                buffer += block
                if len(buffer) > 2 * 1024 * 1024:
                    raise ValueError("Codex configuration response exceeds cap")
        raise TimeoutError("Codex configuration API timed out")
    try:
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "folder-agent-check", "version": "0.1.5"}}})
        receive(1)
        send({"method": "initialized"})
        send({"id": 2, "method": "config/read", "params": {"cwd": str(Path.cwd()), "includeLayers": False}})
        config = receive(2)["config"]
        if not isinstance(config, dict) or any(not isinstance(config.get(key, {}), dict) for key in ("plugins", "marketplaces")):
            raise ValueError("Codex configuration shape is unsupported")
        return {key: config.get(key, {}) for key in ("plugins", "marketplaces")}
    finally:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=2)
        process.stdin.close()
        process.stdout.close()


def codex_ce_installation(home, deadline):
    """Select one enabled registration globally before querying its marketplace."""
    settings = read_codex_config(deadline)
    registrations = []
    for key, value in settings.get("plugins", {}).items():
        if key.split("@", 1)[0] != "compound-engineering":
            continue
        if not isinstance(value, dict) or type(value.get("enabled")) is not bool:
            raise ValueError("Compound Engineering enable state is unknown")
        if value["enabled"]:
            registrations.append(key)
    if len(registrations) != 1:
        raise ValueError("Expected exactly one enabled Compound Engineering registration")
    parts = registrations[0].split("@")
    if len(parts) != 2 or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", parts[1]):
        raise ValueError("Unsupported Compound Engineering registration")
    name = parts[1]
    market = settings["marketplaces"][name]
    official = "https://github.com/everyinc/compound-engineering-plugin"
    if not isinstance(market, dict) or not isinstance(market.get("source"), str) or market["source"].removesuffix(".git").lower() != official:
        raise ValueError("Compound Engineering marketplace is not the official upstream")
    listing = json.loads(command(["codex", "plugin", "list", "--marketplace", name, "--json"], timeout=remaining_time(deadline, 15)))
    installed = [x for x in listing["installed"] if x.get("name") == "compound-engineering" and x.get("enabled") is True]
    if len(installed) != 1:
        raise ValueError("Expected exactly one enabled Compound Engineering installation")
    row = installed[0]
    if row.get("pluginId") != registrations[0] or row.get("marketplaceName") != name:
        raise ValueError("Compound Engineering inventory conflicts with registration")
    source = row.get("marketplaceSource", {})
    if not isinstance(source, dict) or source.get("sourceType") != "git" or not isinstance(source.get("source"), str) or source["source"].removesuffix(".git").lower() != official:
        raise ValueError("Compound Engineering inventory source is not official")
    version = row["version"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?", version):
        raise ValueError("Invalid installed Compound Engineering version")
    # Supported Codex versioned cache layout; never substitute the source checkout.
    root = home / "plugins" / "cache" / name / "compound-engineering" / version
    if not root.is_dir() or root.is_symlink():
        raise ValueError("Installed Compound Engineering cache is unavailable")
    manifest = read_json(root / ".codex-plugin/plugin.json")
    if not isinstance(manifest, dict) or manifest.get("name") != "compound-engineering" or manifest.get("version") != version:
        raise ValueError("Installed Compound Engineering manifest conflicts with inventory")
    return version, root


def verify_ce_bytes(root, revision, deadline):
    """Verify regular package files against official Git blobs, not source HEAD."""
    tree = json.loads(command(["gh", "api", f"repos/EveryInc/compound-engineering-plugin/git/trees/{revision}?recursive=1", "--hostname", "github.com"], timeout=remaining_time(deadline, 8)))
    if not isinstance(tree, dict) or tree.get("truncated") or not tree.get("tree"):
        raise ValueError("Official Compound Engineering tree is incomplete")
    expected = {}
    for row in tree["tree"]:
        remaining_time(deadline, CE_CHECK_BUDGET)
        path = row["path"]
        if Path(path).is_absolute() or ".." in Path(path).parts:
            raise ValueError("Invalid official package path")
        if row.get("mode") == "120000" and path.startswith(("skills/", ".codex-plugin/", "commands/", "agents/")):
            raise ValueError("Unsupported symlink in active Compound Engineering content")
        if row.get("type") == "blob" and row.get("mode") in ("100644", "100755"):
            expected[path] = row["sha"]
    if ".codex-plugin/plugin.json" not in expected or not any(x.startswith("skills/") for x in expected):
        raise ValueError("Official Compound Engineering package files are missing")
    mismatches = []
    base = root.resolve()
    for path, sha in expected.items():
        remaining_time(deadline, CE_CHECK_BUDGET)
        file = root / path
        parts = Path(path).parts
        linked = any((root / Path(*parts[:i])).is_symlink() for i in range(1, len(parts) + 1))
        if not file.is_file() or linked or not file.resolve().is_relative_to(base):
            mismatches.append(path)
            continue
        data = file.read_bytes()
        actual = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
        if actual != sha:
            mismatches.append(path)
    for directory in ("skills", "commands", "agents", ".codex-plugin"):
        if (root / directory).is_symlink():
            mismatches.append(directory + "/")
            continue
        for file in (root / directory).rglob("*"):
            remaining_time(deadline, CE_CHECK_BUDGET)
            relative = file.relative_to(root).as_posix()
            if file.is_file() and not file.is_symlink() and file.suffix == ".pyc" and file.parent.name == "__pycache__":
                continue
            if (file.is_file() or file.is_symlink()) and relative not in expected:
                mismatches.append(relative)
    return len(expected), sorted(set(mismatches))


def check_ce(client):
    result = {"client": client, "checked_at": stamp(), "status": "unknown"}
    deadline = time.monotonic() + CE_CHECK_BUDGET
    try:
        if client == "codex":
            home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
            version, installed_root = codex_ce_installation(home, deadline)
            revision = None
        else:
            home = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
            records = read_json(home / "plugins/installed_plugins.json")["plugins"]
            installed = [row for key, rows in records.items() if key.startswith("compound-engineering@") for row in rows]
            if len(installed) != 1:
                raise ValueError("Expected exactly one Compound Engineering installation")
            version, revision = installed[0]["version"], installed[0].get("gitCommitSha")
        result.update(installed_version=version, installed_revision=revision)
        upstream_revision = command(["gh", "api", "repos/EveryInc/compound-engineering-plugin/commits/main", "--hostname", "github.com", "--jq", ".sha"], timeout=remaining_time(deadline, 8)).decode().strip()
        encoded = command(["gh", "api", f"repos/EveryInc/compound-engineering-plugin/contents/plugin.json?ref={upstream_revision}", "--hostname", "github.com", "--jq", ".content"], timeout=remaining_time(deadline, 8))
        upstream = json.loads(base64.b64decode(encoded))["version"]
        result.update(upstream_version=upstream, upstream_revision=upstream_revision)
        if client == "codex" and version == upstream:
            count, mismatches = verify_ce_bytes(installed_root, upstream_revision, deadline)
            result.update(verified_files=count, mismatched_files=mismatches,
                          installed_path=str(installed_root), verification_method="official_git_blobs")
            if mismatches:
                result["status"] = "outdated"
            else:
                revision = upstream_revision
                result.update(installed_revision=revision, status="current")
        elif client == "codex":
            result["status"] = "outdated"
        else:
            result["status"] = judge_freshness(version, revision, upstream, upstream_revision)
        remaining_time(deadline, CE_CHECK_BUDGET)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired) as error:
        result["status"] = "unknown"
        result["error"] = str(error)
        if isinstance(error, PreflightTimeout):
            result["error_kind"] = "preflight_timeout"
            result["timeout_seconds"] = CE_CHECK_BUDGET
        elif isinstance(error, subprocess.TimeoutExpired):
            result["error_kind"] = "inventory_timeout" if list(error.cmd[:3]) == ["codex", "plugin", "list"] else "upstream_timeout"
            result["timeout_seconds"] = error.timeout
        elif isinstance(error, TimeoutError):
            result["error_kind"] = "configuration_timeout"
    return result


def ce_entry(tool, data):
    if tool.lower() == "skill":
        return bool(re.match(r"(?:compound-engineering:)?(?:ce-[a-z-]+|lfg)$", data.get("skill", "")))
    candidate = data.get("file_path", data.get("path", data.get("command", data.get("cmd", ""))))
    return isinstance(candidate, str) and bool(re.search(r"compound-engineering[^\s]*/skills/(?:ce-[a-z-]+|lfg)/SKILL\.md", candidate))


def find_root(cwd):
    path = Path(cwd).resolve()
    return next((p for p in [path, *path.parents] if (p / ".folder-agent/config.json").is_file()), None)


def hook(event, client):
    kind = event.get("hook_event_name")
    if kind == "PreToolUse" and ce_entry(event.get("tool_name", ""), event.get("tool_input", {})):
        result = check_ce(client)
        if result["status"] != "current":
            return {"hookSpecificOutput": {"hookEventName": kind, "permissionDecision": "deny",
                    "permissionDecisionReason": "Compound Engineering preflight: " + json.dumps(result) +
                    ". Update with the client plugin manager, recheck, then read the current skill."}}
        return {"hookSpecificOutput": {"hookEventName": kind, "additionalContext": "Compound Engineering preflight: " + json.dumps(result)}}
    root = find_root(event.get("cwd", os.getcwd()))
    if kind in ("SessionStart", "UserPromptSubmit"):
        context = RULE
        if kind == "SessionStart":
            context += "\nFolder Agent version check: " + json.dumps(check_latest())
            context += ("\nIf versions differ, report them and update through this client's plugin manager before using Folder Agent. "
                        "If the check is unknown or invalid, retry check-latest and report the unresolved status. "
                        "Never claim an unavailable check is current. This check does not install updates.")
        if root:
            cfg = config(root)
            context += f"\nProject: {root}\nRole: {cfg['role']}\nRead in order: {', '.join(cfg['read_order'])}\nSession ID: {event.get('session_id', 'unavailable')}"
            if event.get("session_id"):
                path = session_path(root, event["session_id"])
                if path.exists():
                    state = read_json(path)
                    if state.get("new_chat"):
                        context += ("\nThe pending fresh-chat handoff is stale; refresh its checkpoint before showing the notice."
                                    if stale(root, state) else
                                    "\nShow this pending notice in your visible reply:\n" + state["new_chat"]["notice"])
        return {"hookSpecificOutput": {"hookEventName": kind, "additionalContext": context}}
    if kind == "Stop" and root and not event.get("stop_hook_active") and event.get("session_id"):
        path = session_path(root, event["session_id"])
        if path.exists():
            state = read_json(path)
            if (not state.get("closed") or state.get("new_chat")) and stale(root, state):
                return {"decision": "block", "reason": "Save a folder-agent checkpoint with verified evidence, unresolved work, and the next step for this session. The handoff is absent or stale. Do not claim completion or create a new chat automatically."}
            if state.get("new_chat"):
                transition = state["new_chat"]
                message = event.get("last_assistant_message") or ""
                if all(part in message for part in ("Start a new chat now", transition["reason"], transition["prompt"])):
                    return {}
                notice = transition["notice"]
                return {"decision": "block", "systemMessage": notice,
                        "reason": "Show this entire notice in your visible reply, including its pasteable prompt. Do not create a chat automatically.\n\n" + notice}
    return {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("init", "start", "revise", "checkpoint", "finish", "audit"):
        p = sub.add_parser(name)
        p.add_argument("root", type=Path)
        if name == "init":
            p.add_argument("--role", required=True)
            p.add_argument("--read", action="append", default=[])
        else:
            p.add_argument("--session", required=True)
        if name in ("start", "revise", "checkpoint"):
            p.add_argument("--" + ("report" if name == "checkpoint" else "brief"), type=Path, required=True)
    for name in ("check-ce", "hook"):
        p = sub.add_parser(name)
        p.add_argument("--client", choices=("codex", "claude"), required=True)
    sub.add_parser("check-latest")
    args = parser.parse_args()
    event = {}
    try:
        if args.action == "hook":
            event = json.load(sys.stdin)
            result = hook(event, args.client)
        elif args.action == "check-ce":
            result = check_ce(args.client)
            print(json.dumps(result))
            return 0 if result["status"] == "current" else 1
        elif args.action == "check-latest":
            result = check_latest()
            print(json.dumps(result))
            return 0 if result["status"] == "current" else 1
        else:
            root = args.root.resolve(strict=True)
            if args.action == "init":
                result = init(root, args.role, args.read)
            elif args.action == "start":
                result = start(root, args.session, read_json(args.brief))
            elif args.action == "revise":
                result = revise(root, args.session, read_json(args.brief))
            elif args.action == "checkpoint":
                result = checkpoint(root, args.session, read_json(args.report))
            else:
                state_path = session_path(root, args.session)
                state = read_json(state_path)
                is_stale = stale(root, state)
                if args.action == "finish":
                    if is_stale:
                        raise ValueError("Checkpoint is absent or stale; checkpoint before finishing")
                    state["closed"] = True
                    save_json(state_path, state)
                result = {"task": state["brief"]["task_id"], "closed": state["closed"], "stale": is_stale}
        print(json.dumps(result))
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired) as error:
        if args.action == "hook":
            message = f"Folder-agent hook could not validate context: {error}"
            result = {"systemMessage": message}
            if isinstance(event, dict) and event.get("hook_event_name") == "Stop" and not event.get("stop_hook_active"):
                result.update(decision="block", reason=message + ". Repair the context or report the unresolved validation failure.")
            print(json.dumps(result))
            return 0
        print(json.dumps({"error": str(error)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
