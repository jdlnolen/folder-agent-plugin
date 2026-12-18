import importlib.util
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "plugins/folder-agent/skills/folder-agent/scripts/folder_agent.py"


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "architecture.md").write_text("Current architecture\n")
        (self.root / "app.txt").write_text("before\n")
        self.brief = {
            "task_id": "fix-export", "objective": "Fix the export",
            "done_when": ["An export contains all rows"],
            "constraints": ["Do not publish customer data"],
            "read_files": ["architecture.md"], "work_files": ["app.txt"],
        }
        self.report = {
            "verified": [{"claim": "Export includes all rows", "evidence": "local fixture: 3/3 rows"}],
            "unresolved": ["Production export untested"], "next_step": "Check the production fixture",
            "lessons": ["Count rows before accepting an export"],
        }
        (self.root / "brief.json").write_text(json.dumps(self.brief))
        (self.root / "report.json").write_text(json.dumps(self.report))

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args, event=None, expected=0):
        result = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)],
                                input=json.dumps(event) if event else None,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def init(self):
        self.run_cli("init", self.root, "--role", "Export maintainer", "--read", "architecture.md")

    def start(self, session="s1"):
        return self.run_cli("start", self.root, "--session", session, "--brief", self.root / "brief.json")

    def checkpoint(self, session="s1"):
        return self.run_cli("checkpoint", self.root, "--session", session, "--report", self.root / "report.json")

    def hook(self, event="Stop", session="s1", **extra):
        return self.run_cli("hook", "--client", "codex", event={
            "hook_event_name": event, "cwd": str(self.root), "session_id": session, **extra})

    def test_existing_instructions_survive_idempotent_init(self):
        (self.root / "AGENTS.md").write_text("User instructions.\n")
        self.init()
        before = (self.root / "AGENTS.md").read_bytes()
        self.init()
        self.assertEqual(before, (self.root / "AGENTS.md").read_bytes())
        self.assertTrue(before.startswith(b"User instructions."))

    def test_checkpoint_gate_and_fresh_handoff(self):
        self.init()
        self.start()
        self.assertEqual(self.hook()["decision"], "block")
        checkpoint = self.checkpoint()
        self.assertEqual(self.hook(), {})
        text = Path(checkpoint["handoff"]).read_text()
        self.assertIn("local fixture: 3/3 rows", text)
        self.assertIn("Production export untested", text)
        self.assertIn("Do not publish customer data", text)
        (self.root / "app.txt").write_text("after\n")
        self.assertEqual(self.hook()["decision"], "block")
        self.assertEqual(self.hook(stop_hook_active=True), {})

    def test_git_catches_new_files_outside_declared_work_files(self):
        self.init()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.start()
        self.checkpoint()
        self.assertEqual(self.hook(), {})
        (self.root / "new-file.txt").write_text("new work\n")
        self.assertEqual(self.hook()["decision"], "block")

    def test_git_tracked_unstaged_staged_and_deleted_changes(self):
        self.init()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "app.txt"], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null",
                        "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture"], check=True)
        self.start()
        self.checkpoint()
        (self.root / "app.txt").write_text("unstaged change")
        self.assertEqual(self.hook()["decision"], "block")
        self.checkpoint()
        subprocess.run(["git", "-C", str(self.root), "add", "app.txt"], check=True)
        self.assertEqual(self.hook()["decision"], "block")
        self.checkpoint()
        (self.root / "app.txt").unlink()
        self.assertEqual(self.hook()["decision"], "block")

    def test_sessions_do_not_overwrite_each_other(self):
        self.init()
        one = self.start("session/one")
        two = self.start("session/two")
        self.assertNotEqual(one["state"], two["state"])
        self.checkpoint("session/one")
        self.assertEqual(self.hook(session="session/one"), {})
        self.assertEqual(self.hook(session="session/two")["decision"], "block")
        self.run_cli("start", self.root, "--session", "session/one", "--brief", self.root / "brief.json", expected=1)

    def test_rejects_escape_and_symlinks_without_writes(self):
        self.init()
        with tempfile.TemporaryDirectory(dir=self.root.parent) as external:
            outside = Path(external) / "outside.md"
            outside.write_text("Private context outside this project\n")
            (self.root / "escape").symlink_to(external, target_is_directory=True)
            for path in [os.path.relpath(outside, self.root), "escape/outside.md"]:
                self.brief["read_files"] = [path]
                (self.root / "brief.json").write_text(json.dumps(self.brief))
                self.run_cli("start", self.root, "--session", "s1", "--brief", self.root / "brief.json", expected=1)
                self.assertFalse(list((self.root / ".folder-agent/sessions").glob("*.json")))

    def test_handoff_tampering_invalidates_checkpoint(self):
        self.init()
        self.start()
        result = self.checkpoint()
        Path(result["handoff"]).write_text("Old or unverified handoff")
        self.assertEqual(self.hook()["decision"], "block")

    def test_empty_evidence_is_rejected_and_finish_requires_checkpoint(self):
        self.init()
        self.start()
        self.run_cli("finish", self.root, "--session", "s1", expected=1)
        self.report["verified"][0]["evidence"] = ""
        (self.root / "report.json").write_text(json.dumps(self.report))
        self.run_cli("checkpoint", self.root, "--session", "s1", "--report", self.root / "report.json", expected=1)
        self.report["verified"] = []
        (self.root / "report.json").write_text(json.dumps(self.report))
        self.checkpoint()
        self.run_cli("finish", self.root, "--session", "s1")
        self.assertEqual(self.hook(), {})

    def test_directory_scope_and_nested_repository_can_checkpoint(self):
        self.init()
        folder = self.root / "outputs"
        folder.mkdir()
        (folder / "result.txt").write_text("first")
        (self.root / "output-link").symlink_to(folder, target_is_directory=True)
        for index, work_path in enumerate(["outputs", "output-link"]):
            self.brief["work_files"] = [work_path]
            (self.root / "brief.json").write_text(json.dumps(self.brief))
            session = f"directory-{index}"
            self.start(session)
            self.checkpoint(session)
            self.assertEqual(self.hook(session=session), {})
            (folder / "result.txt").write_text(str(index))
            self.assertEqual(self.hook(session=session)["decision"], "block")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        (self.root / "external-link").symlink_to(self.root.parent, target_is_directory=True)
        nested = self.root / "nested-repo"
        nested.mkdir()
        subprocess.run(["git", "init", "-q", str(nested)], check=True)
        (nested / "code.txt").write_text("first")
        self.brief["work_files"] = ["app.txt"]
        (self.root / "brief.json").write_text(json.dumps(self.brief))
        self.start("nested")
        self.checkpoint("nested")
        self.assertEqual(self.hook(session="nested"), {})
        (nested / "code.txt").write_text("second")
        self.assertEqual(self.hook(session="nested")["decision"], "block")

    def test_corrected_brief_replaces_old_goal_and_invalidates_handoff(self):
        self.init()
        self.start()
        self.checkpoint()
        self.brief["objective"] = "Export selected rows in source order"
        self.brief["constraints"] = ["Preserve source ordering"]
        (self.root / "brief.json").write_text(json.dumps(self.brief))
        self.run_cli("revise", self.root, "--session", "s1", "--brief", self.root / "brief.json")
        self.assertEqual(self.hook()["decision"], "block")
        handoff = Path(self.checkpoint()["handoff"]).read_text()
        self.assertIn(self.brief["objective"], handoff)
        self.assertIn("Preserve source ordering", handoff)
        self.assertNotIn("Do not publish customer data", handoff)

    def test_handoff_includes_work_scope(self):
        self.init()
        self.start()
        self.assertIn("app.txt", Path(self.checkpoint()["handoff"]).read_text())

    def test_new_chat_notice_has_pasteable_handoff_in_both_clients(self):
        self.init()
        self.start()
        self.report["new_chat"] = {"reason": "A rejected assumption keeps returning"}
        (self.root / "report.json").write_text(json.dumps(self.report))
        result = self.checkpoint()
        notice = result["new_chat"]["notice"]
        prompt = result["new_chat"]["prompt"]
        self.assertIn("Start a new chat now", notice)
        self.assertIn(self.report["new_chat"]["reason"], notice)
        self.assertIn(prompt, notice)
        self.assertIn(str(self.root), prompt)
        self.assertIn(str(self.root / result["new_chat"]["snapshot"]), prompt)
        self.assertIn(self.brief["objective"], prompt)
        self.assertIn(self.report["next_step"], prompt)
        self.assertIn(prompt, Path(result["handoff"]).read_text())
        for client in ("codex", "claude"):
            event = {"cwd": str(self.root), "session_id": "s1"}
            stop = self.run_cli("hook", "--client", client, event={**event, "hook_event_name": "Stop"})
            self.assertEqual(stop["decision"], "block")
            self.assertEqual(stop["systemMessage"], notice)
            self.assertIn(notice, stop["reason"])
            prompt_hook = self.run_cli("hook", "--client", client, event={**event, "hook_event_name": "UserPromptSubmit"})
            self.assertIn(notice, prompt_hook["hookSpecificOutput"]["additionalContext"])
            self.assertEqual(self.run_cli("hook", "--client", client, event={**event, "hook_event_name": "Stop", "stop_hook_active": True}), {})
        (self.root / "app.txt").write_text("Changed after checkpoint")
        stale_notice = self.hook()
        self.assertEqual(stale_notice["decision"], "block")
        self.assertNotIn("systemMessage", stale_notice)
        self.assertNotIn(prompt, self.hook("UserPromptSubmit")["hookSpecificOutput"]["additionalContext"])

    def test_new_task_handoff_preserves_current_task_and_uses_target_brief(self):
        self.init()
        source = self.start()
        target = {**self.brief, "task_id": "add-preview", "objective": "Add an export preview", "constraints": ["Preview must be read-only"]}
        self.report["new_chat"] = {"reason": "The export fix is done; preview is a separate task", "brief": target}
        (self.root / "report.json").write_text(json.dumps(self.report))
        result = self.checkpoint()
        self.assertIn(target["objective"], result["new_chat"]["prompt"])
        self.assertNotIn("Goal: " + self.brief["objective"], result["new_chat"]["prompt"])
        self.assertIn("Preview must be read-only", Path(result["handoff"]).read_text())
        self.assertEqual(json.loads(Path(source["state"]).read_text())["brief"]["task_id"], "fix-export")
        self.run_cli("finish", self.root, "--session", "s1")
        self.assertIn(result["new_chat"]["notice"], self.hook()["reason"])

    def test_plain_checkpoint_and_revision_clear_pending_notice(self):
        self.init()
        self.start()
        self.report["new_chat"] = {"reason": "Context is unreliable"}
        (self.root / "report.json").write_text(json.dumps(self.report))
        self.assertIn("new_chat", self.checkpoint())
        self.run_cli("revise", self.root, "--session", "s1", "--brief", self.root / "brief.json")
        self.assertNotIn("Start a new chat now", self.hook()["reason"])
        self.checkpoint()
        del self.report["new_chat"]
        (self.root / "report.json").write_text(json.dumps(self.report))
        self.checkpoint()
        self.assertEqual(self.hook(), {})

    def test_closed_pending_notice_can_be_refreshed_then_cleared(self):
        self.init()
        started = self.start()
        self.report["new_chat"] = {"reason": "The next objective needs a separate chat"}
        (self.root / "report.json").write_text(json.dumps(self.report))
        self.checkpoint()
        self.run_cli("finish", self.root, "--session", "s1")
        (self.root / "app.txt").write_text("changed after finish")
        self.assertEqual(self.hook()["decision"], "block")
        self.checkpoint()
        state = json.loads(Path(started["state"]).read_text())
        self.assertTrue(state["closed"])
        self.assertEqual(state["brief"]["task_id"], self.brief["task_id"])
        del self.report["new_chat"]
        (self.root / "report.json").write_text(json.dumps(self.report))
        self.checkpoint()
        self.assertEqual(self.hook(), {})

    def test_complete_visible_notice_passes_but_incomplete_delivery_blocks(self):
        self.init()
        self.start()
        self.report["new_chat"] = {"reason": "Corrected context keeps being lost"}
        (self.root / "report.json").write_text(json.dumps(self.report))
        result = self.checkpoint()["new_chat"]
        self.assertEqual(self.hook(last_assistant_message=result["notice"]), {})
        for missing in ("Start a new chat now", result["reason"], result["prompt"]):
            self.assertEqual(self.hook(last_assistant_message=result["notice"].replace(missing, ""))["decision"], "block")

    def test_copied_prompt_keeps_its_snapshot_after_source_checkpoint(self):
        self.init()
        self.start()
        self.report["new_chat"] = {"reason": "Preview is a different task", "brief": {**self.brief, "task_id": "preview", "objective": "Add preview", "constraints": ["Preview must be read-only"]}}
        (self.root / "report.json").write_text(json.dumps(self.report))
        result = self.checkpoint()
        snapshot = self.root / result["new_chat"]["snapshot"]
        original = snapshot.read_bytes()
        self.assertIn(str(snapshot), result["new_chat"]["prompt"])
        snapshot.write_text("Tampered next-task scope")
        self.assertEqual(self.hook()["decision"], "block")
        snapshot.write_bytes(original)
        self.assertEqual(self.hook(last_assistant_message=result["new_chat"]["notice"]), {})
        del self.report["new_chat"]
        (self.root / "report.json").write_text(json.dumps(self.report))
        self.checkpoint()
        self.assertEqual(snapshot.read_bytes(), original)
        self.assertIn(b"Preview must be read-only", original)
        self.assertNotEqual(snapshot, Path(result["handoff"]))

    def test_validation_error_blocks_stop_once(self):
        self.init()
        self.start()
        self.checkpoint()
        (self.root / ".folder-agent/config.json").write_text("{}")
        self.assertEqual(self.hook().get("decision"), "block")
        self.assertNotEqual(self.hook(stop_hook_active=True).get("decision"), "block")

    def test_a_distinct_task_requires_another_chat_after_finish(self):
        self.init()
        self.start()
        self.checkpoint()
        self.run_cli("finish", self.root, "--session", "s1")
        self.brief["task_id"] = "another-task"
        (self.root / "brief.json").write_text(json.dumps(self.brief))
        self.run_cli("start", self.root, "--session", "s1", "--brief", self.root / "brief.json", expected=1)


class CodexInventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('codex_folder_agent', SCRIPT)
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.root = self.home/'plugins/cache/official/compound-engineering/3.39.0'
        self.contents = {'.codex-plugin/plugin.json':json.dumps({'name':'compound-engineering','version':'3.39.0'}).encode(),
                         'plugin.json':b'{}','skills/demo/SKILL.md':b'official skill'}
        for path,data in self.contents.items():
            f=self.root/path;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(data)
        self.config='[plugins."compound-engineering@official"]\nenabled=true\n[marketplaces.official]\nsource="https://github.com/EveryInc/compound-engineering-plugin.git"\n'
        self.row={'name':'compound-engineering','pluginId':'compound-engineering@official','enabled':True,'version':'3.39.0','marketplaceName':'official','marketplaceSource':{'sourceType':'git','source':'https://github.com/EveryInc/compound-engineering-plugin.git'}}
        self.tree={'tree':[{'path':p,'type':'blob','mode':'100644','sha':self.module.hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()} for p,b in self.contents.items()]}
        self.calls=[]

    def check(self, timeout=False, effective=None):
        (self.home/'config.toml').write_text(self.config)
        def command(args,cwd=None,timeout=8):
            self.calls.append((args,timeout))
            if args[0]=='codex':
                self.assertIn('--marketplace',args);self.assertEqual(args[args.index('--marketplace')+1],'official')
                if timeout<9:raise subprocess.TimeoutExpired(args,timeout)
                return json.dumps({'installed':[self.row]}).encode()
            if '/git/trees/' in args[2]:return json.dumps(self.tree).encode()
            if '/contents/' in args[2]:return base64.b64encode(json.dumps({'version':'3.39.0'}).encode())
            return b'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
        if timeout:
            def command(args,**kw):raise subprocess.TimeoutExpired(args,kw.get('timeout',8))
        with patch.dict(os.environ,{'CODEX_HOME':str(self.home)}),patch.object(self.module,'read_codex_config',return_value=effective or self.module.tomllib.loads(self.config)),patch.object(self.module,'command',side_effect=command):
            return self.module.check_ce('codex')

    def test_scoped_slow_inventory_and_installed_bytes_establish_revision(self):
        r=self.check();self.assertEqual(r['status'],'current');self.assertEqual(r['installed_revision'],'a'*40);self.assertEqual(r['verified_files'],3)
        self.assertEqual([x[0] for x in self.calls if x[0][0]=='codex'],[['codex','plugin','list','--marketplace','official','--json']])
        self.assertLessEqual(self.calls[0][1],30)

    def test_modified_or_missing_installed_bytes_are_not_current(self):
        (self.root/'skills/demo/SKILL.md').write_text('modified')
        self.assertEqual(self.check()['status'],'outdated')
        (self.root/'skills/demo/SKILL.md').unlink()
        self.assertEqual(self.check()['status'],'outdated')

    def test_extra_active_skill_is_not_current(self):
        (self.root/'skills/extra').mkdir();(self.root/'skills/extra/SKILL.md').write_text('extra')
        self.assertEqual(self.check()['status'],'outdated')

    def test_global_duplicate_registration_stops_before_scoped_query(self):
        self.config+='[plugins."compound-engineering@other"]\nenabled=true\n'
        self.assertEqual(self.check()['status'],'unknown');self.assertFalse(self.calls)

    def test_disabled_unknown_and_unofficial_registration_stop(self):
        original=self.config
        for config in (original.replace('enabled=true','enabled=false'),original.replace('enabled=true',''),original.replace('EveryInc/compound-engineering-plugin','other/repo')):
            self.config=config;self.assertEqual(self.check()['status'],'unknown')
        self.assertFalse(self.calls)

    def test_inventory_identity_conflict_is_unknown(self):
        self.row['marketplaceName']='other';self.assertEqual(self.check()['status'],'unknown')

    def test_source_checkout_marker_does_not_replace_installed_bytes(self):
        (self.root/'skills/demo/SKILL.md').write_text('stale bytes')
        (self.home/'.codex-marketplace-install.json').write_text(json.dumps({'revision':'a'*40}))
        self.assertEqual(self.check()['status'],'outdated')

    def test_truncated_upstream_and_runtime_symlink_are_unknown(self):
        self.tree['truncated']=True;self.assertEqual(self.check()['status'],'unknown')
        self.tree.pop('truncated');self.tree['tree'].append({'path':'skills/alias','type':'blob','mode':'120000','sha':'0'*40})
        self.assertEqual(self.check()['status'],'unknown')

    def test_symlinked_runtime_directory_is_not_current(self):
        (self.root/'skills').rename(self.root/'copied-skills')
        (self.root/'skills').symlink_to(self.root/'copied-skills',target_is_directory=True)
        self.assertEqual(self.check()['status'],'outdated')

    def test_effective_project_duplicate_overrides_user_file(self):
        effective=self.module.tomllib.loads(self.config)
        effective['plugins']['compound-engineering@project']={'enabled':True}
        self.assertEqual(self.check(effective=effective)['status'],'unknown')
        self.assertFalse(self.calls)

    def test_all_official_api_requests_pin_github_hostname(self):
        self.assertEqual(self.check()['status'],'current')
        for args,_ in self.calls:
            if args[0]=='gh':self.assertEqual(args[args.index('--hostname')+1],'github.com')

    def test_pycache_directory_does_not_hide_an_extra_skill(self):
        path=self.root/'skills/__pycache__/unexpected/SKILL.md'
        path.parent.mkdir(parents=True);path.write_text('unexpected skill')
        self.assertEqual(self.check()['status'],'outdated')

    def test_malformed_inventory_source_and_manifest_fail_unknown(self):
        for source in (None, [], 'unexpected', {'sourceType':'git','source':7}):
            self.row['marketplaceSource']=source
            self.assertEqual(self.check()['status'],'unknown')
        self.row['marketplaceSource']={'sourceType':'git','source':'https://github.com/EveryInc/compound-engineering-plugin.git'}
        (self.root/'.codex-plugin/plugin.json').write_text('[]')
        self.assertEqual(self.check()['status'],'unknown')

    def test_malformed_inventory_row_fails_unknown(self):
        self.row=[]
        self.assertEqual(self.check()['status'],'unknown')

    def test_total_preflight_budget_exhaustion_is_unknown(self):
        with patch.object(self.module, "codex_ce_installation", return_value=("3.39.0", self.root)), patch.object(self.module.time, "monotonic", side_effect=[0, self.module.CE_CHECK_BUDGET]):
            result = self.module.check_ce("codex")
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["error_kind"], "preflight_timeout")

    def test_unsupported_host_rejects_before_spawning(self):
        with patch.object(self.module.os, "name", "nt"), patch.object(self.module.subprocess, "Popen") as launch:
            with self.assertRaisesRegex(OSError, "POSIX"):
                self.module.read_codex_config(self.module.time.monotonic() + 60)
        launch.assert_not_called()

    def test_hook_budgets_leave_time_for_preflight_cleanup(self):
        plugin_root = SCRIPT.parents[3]
        for file in ("codex.json", "hooks.json"):
            data = json.loads((plugin_root / "hooks" / file).read_text())
            timeout = data["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"]
            self.assertGreaterEqual(timeout, self.module.CE_CHECK_BUDGET + 15)

    def test_timeout_remains_unknown_and_classified(self):
        r=self.check(timeout=True);self.assertEqual(r['status'],'unknown');self.assertEqual(r['error_kind'],'inventory_timeout');self.assertLessEqual(r['timeout_seconds'],30)


class FreshnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("folder_agent", SCRIPT)
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def test_version_and_revision_must_both_match(self):
        judge = self.module.judge_freshness
        self.assertEqual(judge("3.32.0", "a", "3.32.0", "a"), "current")
        self.assertEqual(judge("3.31.1", "a", "3.32.0", "a"), "outdated")
        self.assertEqual(judge("3.32.0", "old", "3.32.0", "new"), "outdated")
        self.assertEqual(judge(None, None, "3.32.0", "new"), "unknown")

    def test_entry_detection_does_not_match_incidental_prose(self):
        detect = self.module.ce_entry
        self.assertTrue(detect("Skill", {"skill": "compound-engineering:ce-work"}))
        self.assertTrue(detect("Bash", {"command": "cat /tmp/compound-engineering/3/skills/ce-work/SKILL.md"}))
        self.assertFalse(detect("Write", {"content": "Discuss compound engineering"}))
        self.assertFalse(detect("Bash", {"command": "python3 folder_agent.py check-ce --client codex"}))

    def test_pretool_gate_current_outdated_and_unknown(self):
        event = {"hook_event_name": "PreToolUse", "tool_name": "Skill",
                 "tool_input": {"skill": "compound-engineering:ce-work"}}
        for status in ("current", "outdated", "unknown"):
            with self.subTest(status=status), patch.object(self.module, "check_ce", return_value={"status": status}):
                result = self.module.hook(event, "codex")["hookSpecificOutput"]
                if status == "current":
                    self.assertIn("additionalContext", result)
                    self.assertNotIn("permissionDecision", result)
                else:
                    self.assertEqual(result["permissionDecision"], "deny")

    def test_check_ce_metadata_parsing_and_unavailable_upstream(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / "plugins").mkdir()
            metadata = home / "plugins/installed_plugins.json"
            metadata.write_text(json.dumps({"plugins": {"compound-engineering@fixture": [
                {"version": "3.32.0", "gitCommitSha": "same-revision"}]}}))
            manifest = base64.b64encode(json.dumps({"version": "3.32.0"}).encode())
            with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": temp}):
                with patch.object(self.module, "command", side_effect=[b"same-revision\n", manifest]):
                    self.assertEqual(self.module.check_ce("claude")["status"], "current")
                with patch.object(self.module, "command", side_effect=subprocess.TimeoutExpired("gh", 8)):
                    self.assertEqual(self.module.check_ce("claude")["status"], "unknown")
                metadata.write_text("{malformed")
                self.assertEqual(self.module.check_ce("claude")["status"], "unknown")

    def plugin_fixture(self, root):
        for name in ("plugin.json", ".codex-plugin/plugin.json", ".claude-plugin/plugin.json"):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"name": "folder-agent", "version": "1.2.3"}))

    def test_latest_compares_installed_version_with_release_repo(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.plugin_fixture(root)
            revision = "a" * 40
            for version, status in (("1.2.3", "current"), ("1.2.4", "outdated")):
                manifest = base64.b64encode(json.dumps({"name": "folder-agent", "version": version}).encode())
                with self.subTest(version=version), patch.object(self.module, "command", side_effect=[revision.encode(), manifest]) as request:
                    result = self.module.check_latest(root)
                    self.assertEqual(result["status"], status)
                    self.assertEqual(result["repository"], "jdlnolen/folder-agent-plugin")
                    self.assertEqual(result["installed_version"], "1.2.3")
                    self.assertEqual(result["upstream_version"], version)
                    self.assertEqual(result["upstream_revision"], revision)
                    self.assertIn("checked_at", result)
                    targets = str(request.call_args_list)
                    self.assertIn("repos/jdlnolen/folder-agent-plugin/", targets)
                    self.assertIn("ref=" + revision, targets)

    def test_latest_reports_unknown_for_unavailable_or_invalid_upstream(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.plugin_fixture(root)
            for failure in (FileNotFoundError("gh unavailable"), subprocess.TimeoutExpired("gh", 8), ValueError("GitHub check failed")):
                with self.subTest(failure=type(failure).__name__), patch.object(self.module, "command", side_effect=failure), patch.object(self.module, "public_github", side_effect=OSError("public check unavailable")):
                    result = self.module.check_latest(root)
                    self.assertEqual(result["status"], "unknown")
                    self.assertEqual(result["installed_version"], "1.2.3")
            wrong_plugin = base64.b64encode(json.dumps({"name": "other-plugin", "version": "1.2.3"}).encode())
            with patch.object(self.module, "command", side_effect=[b"a" * 40, wrong_plugin]):
                self.assertEqual(self.module.check_latest(root)["status"], "unknown")

    def test_latest_uses_anonymous_public_metadata_without_gh(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.plugin_fixture(root)
            revision = "b" * 40
            manifest = base64.b64encode(json.dumps({"name": "folder-agent", "version": "1.2.3"}).encode()).decode()
            with patch.object(self.module, "command", side_effect=FileNotFoundError("gh unavailable")), patch.object(self.module, "public_github", side_effect=[{"sha": revision}, {"content": manifest}]) as requests:
                result = self.module.check_latest(root)
            self.assertEqual(result["status"], "current")
            self.assertEqual(result["upstream_revision"], revision)
            self.assertIn("ref=" + revision, str(requests.call_args_list))

    def test_latest_rejects_inconsistent_installed_manifests(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.plugin_fixture(root)
            (root / "plugin.json").write_text('{"name":"folder-agent","version":"0.0.1"}')
            with patch.object(self.module, "command") as request:
                self.assertEqual(self.module.check_latest(root)["status"], "invalid-install")
                request.assert_not_called()

    def test_session_start_checks_latest_outside_initialized_projects(self):
        with tempfile.TemporaryDirectory() as temp:
            for client in ("codex", "claude"):
                for status in ("current", "outdated", "unknown"):
                    check = {"status": status, "repository": "jdlnolen/folder-agent-plugin", "checked_at": "fixture-time"}
                    with self.subTest(client=client, status=status), patch.object(self.module, "check_latest", return_value=check) as request:
                        output = self.module.hook({"hook_event_name": "SessionStart", "cwd": temp}, client)
                        context = output["hookSpecificOutput"]["additionalContext"]
                        self.assertIn('"status": "' + status + '"', context)
                        self.assertIn("fixture-time", context)
                        self.assertIn("jdlnolen/folder-agent-plugin", context)
                        request.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
