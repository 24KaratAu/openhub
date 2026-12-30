import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

# Sandbox HOME and cwd before importing app modules, which resolve ~ and ./ at import/call time
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SANDBOX = tempfile.mkdtemp(prefix="openhub-test-")
os.environ["HOME"] = SANDBOX
os.chdir(SANDBOX)
sys.path.insert(0, PROJECT_ROOT)

import httpx
from textual.widgets import ListView, Static
from app import cache, claude_plugins
from app.client import GitHubProvider
from app.main import OpenHubApp
from app.screens import PickInstallScreen, PluginManageScreen, RepoDetailsScreen

CALLS = os.path.join(SANDBOX, "calls.jsonl")
DEMO = {"id": "demo@acme", "version": "1.0.0", "scope": "user", "enabled": True, "installedAt": "2026-12-30T00:00:00Z"}
BUILTIN = {"id": "core@builtin", "version": "unknown", "scope": "user", "enabled": True}

# Stands in for the claude CLI: records its arguments, lists two plugins, and fails when told to
FAKE_CLAUDE = f"""#!{sys.executable}
import json, os, sys
with open({CALLS!r}, "a") as f:
    f.write(json.dumps([sys.argv[1:], os.getcwd()]) + "\\n")
if sys.argv[2] == "list":
    print({json.dumps([DEMO, BUILTIN])!r})
else:
    print("ran " + sys.argv[2])
sys.exit(1 if sys.argv[2] == os.environ.get("FAKE_FAIL") else 0)
"""


def calls():
    with open(CALLS) as f:
        return [json.loads(line) for line in f]


async def collect(lines):
    return [line async for line in lines]


class FakeClaudeCase(unittest.TestCase):
    def setUp(self):
        cache.init_db()
        open(CALLS, "w").close()
        bin_dir = os.path.join(SANDBOX, "bin")
        os.makedirs(bin_dir, exist_ok=True)
        with open(os.path.join(bin_dir, "claude"), "w") as f:
            f.write(FAKE_CLAUDE)
        os.chmod(f.name, 0o755)
        env = mock.patch.dict(os.environ, {"PATH": bin_dir})
        env.start()
        self.addCleanup(env.stop)


class TestClaudePlugins(FakeClaudeCase):
    def test_list_hides_builtin_plugins(self):
        self.assertEqual(asyncio.run(claude_plugins.list_plugins()), [DEMO])

    def test_list_is_empty_without_claude_and_raises_on_failure(self):
        with mock.patch.dict(os.environ, {"FAKE_FAIL": "list"}), self.assertRaises(RuntimeError):
            asyncio.run(claude_plugins.list_plugins())
        with mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(asyncio.run(claude_plugins.list_plugins()), [])

    def test_marketplace_rejects_names_that_look_like_options(self):
        text = json.dumps({"name": "acme", "plugins": [{"name": "good", "description": None}, {"name": "--config"}, {"name": "a b"}]})
        self.assertEqual(claude_plugins.parse_marketplace(text), [{"id": "good@acme", "name": "good", "description": ""}])
        for broken in ("not json", "[]", '{"plugins": [{}]}', '{"plugins": [{"name": 1}]}'):
            self.assertEqual(claude_plugins.parse_marketplace(broken), [])

    def test_install_update_and_uninstall_commands(self):
        project = {**DEMO, "scope": "project", "projectPath": os.path.realpath(SANDBOX)}
        asyncio.run(collect(claude_plugins.install_plugin("demo", "acme/repo")))
        asyncio.run(collect(claude_plugins.manage_plugin(DEMO, "update")))
        asyncio.run(collect(claude_plugins.manage_plugin(project, "uninstall")))
        self.assertEqual([c[0] for c in calls()], [
            ["plugin", "install", "demo", "--marketplace", "acme/repo"],
            ["plugin", "marketplace", "update", "acme"],
            ["plugin", "update", "demo@acme", "--scope", "user"],
            ["plugin", "uninstall", "demo@acme", "--scope", "project"],
        ])
        self.assertEqual(calls()[-1][1], project["projectPath"])

    def test_failed_step_stops_and_is_logged(self):
        with mock.patch.dict(os.environ, {"FAKE_FAIL": "marketplace"}):
            lines = asyncio.run(collect(claude_plugins.manage_plugin(DEMO, "update")))
        self.assertTrue(lines[-1].startswith("[FAIL]"))
        self.assertEqual(len(calls()), 1)
        self.assertEqual(cache.get_history_logs()[0]["action"], "failed")

    def test_lookup_tells_no_plugins_from_unreachable(self):
        def lookup(handler):
            async def go():
                provider = GitHubProvider()
                provider.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
                return await provider.fetch_claude_plugins("acme/repo")
            return asyncio.run(go())

        def offline(request):
            raise httpx.ConnectError("offline")

        self.assertEqual(lookup(lambda r: httpx.Response(404)), [])
        self.assertIsNone(lookup(lambda r: httpx.Response(500)))
        self.assertIsNone(lookup(offline))
        self.assertEqual(lookup(lambda r: httpx.Response(200, json={"name": "acme", "plugins": [{"name": "demo"}]})),
                         [{"id": "demo@acme", "name": "demo", "description": ""}])


class TestPluginScreens(FakeClaudeCase):
    """Drives the real app with the fake CLI."""

    def run_app(self, steps, newer_version=None):
        async def nothing(*args):
            return []

        async def go():
            with mock.patch.object(GitHubProvider, "fetch_trending", nothing), \
                 mock.patch.object(GitHubProvider, "fetch_readme", lambda *a: asyncio.sleep(0, "")), \
                 mock.patch("app.main.newer_openhub_version", lambda: asyncio.sleep(0, newer_version)):
                app = OpenHubApp()
                async with app.run_test(size=(140, 45)) as pilot:
                    await steps(app, pilot)
        asyncio.run(go())

    async def wait_for(self, pilot, condition):
        for _ in range(100):
            if condition():
                return
            await pilot.pause(0.05)
        self.fail("timed out")

    def test_installed_view_lists_plugin_and_uninstall_needs_two_presses(self):
        async def steps(app, pilot):
            app.action_switch_view("installed")
            installed = app.query_one("#installed-list", ListView)
            await self.wait_for(pilot, lambda: any(hasattr(i, "plugin") for i in installed.children))
            await pilot.pause()
            self.assertIn("[Plugin] demo@acme", str(installed.children[0].query_one(Static).render()))
            installed.focus()
            installed.index = 0
            await pilot.press("enter")
            await self.wait_for(pilot, lambda: isinstance(app.screen, PluginManageScreen))
            await pilot.press("x")
            await pilot.pause()
            self.assertIsInstance(app.screen, PluginManageScreen)
            await pilot.press("x")
            await self.wait_for(pilot, lambda: any("uninstall" in c[0] for c in calls()))
        self.run_app(steps)

    def test_new_openhub_version_is_announced(self):
        async def steps(app, pilot):
            await self.wait_for(pilot, lambda: any("OpenHub 9.9.9" in n.message for n in app._notifications))
        self.run_app(steps, newer_version="9.9.9")

    def test_details_screen_installs_plugin_repo(self):
        repo = {"id": 1, "name": "repo", "owner": "acme", "full_name": "acme/repo", "description": "",
                "html_url": "", "stars": 1}
        # The fake CLI reports demo@acme as installed, so only the other one may be offered
        offered = [{"id": "demo@acme", "name": "demo", "description": ""},
                   {"id": "extra@acme", "name": "extra", "description": "Odd [/] text"}]

        async def steps(app, pilot):
            cache.save_repositories([repo])
            with mock.patch.object(GitHubProvider, "fetch_claude_plugins", lambda *a: asyncio.sleep(0, offered)):
                app.push_screen(RepoDetailsScreen("acme/repo"))
                await self.wait_for(pilot, lambda: getattr(app.screen, "repo", None))
                await pilot.press("enter")
                await self.wait_for(pilot, lambda: isinstance(app.screen, PickInstallScreen))
                await pilot.pause()
                await pilot.press("enter")
                await self.wait_for(pilot, lambda: any("install" in c[0] for c in calls()))
            self.assertIn(["plugin", "install", "extra", "--marketplace", "acme/repo"], [c[0] for c in calls()])
        self.run_app(steps)

    def test_install_is_hidden_when_the_plugin_is_installed(self):
        repo = {"id": 1, "name": "repo", "owner": "acme", "full_name": "acme/repo", "description": "",
                "html_url": "", "stars": 1}
        offered = [{"id": "demo@acme", "name": "demo", "description": ""}]

        async def steps(app, pilot):
            cache.save_repositories([repo])
            with mock.patch.object(GitHubProvider, "fetch_claude_plugins", lambda *a: asyncio.sleep(0, offered)):
                app.push_screen(RepoDetailsScreen("acme/repo"))
                await self.wait_for(pilot, lambda: getattr(app.screen, "repo", None)
                                    and not app.screen.query_one("#btn-install").display)
                await pilot.press("enter")
                await pilot.pause(0.3)
                self.assertIsInstance(app.screen, RepoDetailsScreen)
        self.run_app(steps)

    def test_details_screen_installs_two_skills_from_one_repo(self):
        repo = {"id": 2, "name": "skills", "owner": "acme", "full_name": "acme/skills", "description": "",
                "html_url": "", "stars": 1}

        async def fake_install(skill, repo_slug):
            path = os.path.join(SANDBOX, ".claude", "skills", skill["name"])
            os.makedirs(path)
            with open(os.path.join(path, "SKILL.md"), "w") as f:
                f.write(f"---\nname: {skill['name']}\nrepository: https://github.com/{repo_slug}\n---\n")
            yield "[SUCCESS]"

        async def steps(app, pilot):
            cache.save_repositories([repo])
            offered = lambda *a: asyncio.sleep(0, [{"name": "one", "path": "one"}, {"name": "two", "path": "two"}])
            with mock.patch.object(GitHubProvider, "fetch_claude_plugins", lambda *a: asyncio.sleep(0, [])), \
                 mock.patch.object(GitHubProvider, "fetch_skills", offered), \
                 mock.patch("app.local_skills.install_skill", fake_install):
                app.push_screen(RepoDetailsScreen("acme/skills"))
                await self.wait_for(pilot, lambda: getattr(app.screen, "repo", None))
                for name in ("one", "two"):
                    self.assertTrue(app.screen.query_one("#btn-install").display)
                    await pilot.press("enter")
                    await self.wait_for(pilot, lambda: isinstance(app.screen, PickInstallScreen))
                    await pilot.pause()
                    self.assertEqual(app.screen.items[0]["name"], name)
                    await pilot.press("enter")
                    await self.wait_for(pilot, lambda: app.screen.query("#btn-dismiss")
                                        and not app.screen.query_one("#btn-dismiss").disabled)
                    self.assertTrue(os.path.exists(os.path.join(SANDBOX, ".claude", "skills", name, "SKILL.md")))
                    app.screen.dismiss()
                    await self.wait_for(pilot, lambda: isinstance(app.screen, RepoDetailsScreen))
                await self.wait_for(pilot, lambda: not app.screen.query_one("#btn-install").display)

            # Reopened, with the repo now also offering a plugin: still nothing to install
            app.pop_screen()
            plugin = [{"id": "one@other", "name": "one", "description": ""}]
            with mock.patch.object(GitHubProvider, "fetch_claude_plugins", lambda *a: asyncio.sleep(0, plugin)), \
                 mock.patch.object(GitHubProvider, "fetch_skills", offered):
                app.push_screen(RepoDetailsScreen("acme/skills"))
                await self.wait_for(pilot, lambda: getattr(app.screen, "skills", None)
                                    and not app.screen.query_one("#btn-install").display)
                await pilot.press("enter")
                await pilot.pause(0.3)
                self.assertIsInstance(app.screen, RepoDetailsScreen)
        self.run_app(steps)


if __name__ == "__main__":
    unittest.main()
