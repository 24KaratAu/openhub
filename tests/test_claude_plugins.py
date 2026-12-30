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
from textual.widgets import Input, ListView, Static
from app import cache, claude_plugins
from app.client import GitHubProvider
from app.main import OpenHubApp
from app.screens import PickInstallScreen, PluginManageScreen, RepoDetailsScreen, SearchScreen
from app.widgets import LazyListView

CALLS = os.path.join(SANDBOX, "calls.jsonl")
DEMO = {"id": "demo@acme", "version": "1.0.0", "scope": "user", "enabled": True, "installedAt": "2026-12-30T00:00:00Z"}
AVAILABLE = [
    {"pluginId": "code-setup@directory", "name": "code-setup", "marketplaceName": "directory", "description": "Set up",
     "source": {"url": "https://github.com/acme/code-setup"}},
    {"pluginId": "code-setup@official", "name": "code-setup", "marketplaceName": "official", "description": "Set up",
     "source": "./plugins/code-setup", "installCount": 9},
    {"pluginId": "helper@directory", "name": "helper", "marketplaceName": "directory", "description": "Code setup [/] help",
     "source": {}, "installCount": 99},
    {"pluginId": "demo@directory", "name": "demo", "marketplaceName": "directory", "source": {}},
    {"pluginId": "--config@directory", "name": "--config", "marketplaceName": "directory", "source": {}},
]
BUILTIN = {"id": "core@builtin", "version": "unknown", "scope": "user", "enabled": True}

# Stands in for the claude CLI: records its arguments, lists two plugins, and fails when told to
FAKE_CLAUDE = f"""#!{sys.executable}
import json, os, sys
with open({CALLS!r}, "a") as f:
    f.write(json.dumps([sys.argv[1:], os.getcwd()]) + "\\n")
if "--available" in sys.argv:
    print({json.dumps({"installed": [DEMO, BUILTIN], "available": AVAILABLE})!r})
elif sys.argv[2] == "list":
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

    def test_catalog_merges_copies_and_ranks_name_matches_first(self):
        catalog = asyncio.run(claude_plugins.plugin_catalog())
        self.assertEqual([(p["id"], bool(p["installed"])) for p in catalog],
                         [("demo@acme", True), ("helper@directory", False), ("code-setup@official", False)])

        def search(query):
            return [p["id"] for p in claude_plugins.search_catalog(catalog, query)]
        self.assertEqual(search("Code Setup"), ["code-setup@official", "helper@directory"])
        self.assertEqual(search("directory code-setup"), ["helper@directory", "code-setup@official"])
        self.assertEqual(search("code nothing"), [])
        self.assertEqual(search("--"), [])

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

    def test_search_installs_a_plugin_and_manages_an_installed_one(self):
        async def search(app, pilot, query):
            app.push_screen(SearchScreen())
            await self.wait_for(pilot, lambda: isinstance(app.screen, SearchScreen) and app.screen.query("#search-input"))
            app.screen.query_one("#search-input", Input).value = query
            results = app.screen.query_one("#search-results-list", ListView)
            await self.wait_for(pilot, lambda: results.children and hasattr(results.children[0], "plugin"))
            await pilot.pause()
            await pilot.press("down", "enter")

        async def steps(app, pilot):
            with mock.patch.object(GitHubProvider, "search", lambda *a: asyncio.sleep(0, [])):
                await search(app, pilot, "code setup")
                await self.wait_for(pilot, lambda: isinstance(app.screen, PickInstallScreen))
                await pilot.pause()
                await pilot.press("enter")
                await self.wait_for(pilot, lambda: ["plugin", "install", "code-setup@official"] in [c[0] for c in calls()])
                await self.wait_for(pilot, lambda: not app.screen.query_one("#btn-dismiss").disabled)
                app.screen.dismiss()
                await search(app, pilot, "demo")
                await self.wait_for(pilot, lambda: isinstance(app.screen, PluginManageScreen))
                await pilot.press("t")
                await self.wait_for(pilot, lambda: any(c[0][1] == "disable" for c in calls()))
        self.run_app(steps)

    def test_late_search_results_keep_the_highlighted_item(self):
        repo = GitHubProvider()._map_repo({
            "id": 1, "full_name": "acme/code-setup", "name": "code-setup", "owner": {"login": "acme"},
            "description": "code setup", "html_url": "https://github.com/acme/code-setup", "updated_at": "2026-01-01"})

        async def steps(app, pilot):
            app.push_screen(SearchScreen())
            await self.wait_for(pilot, lambda: app.plugin_catalog and app.screen.query("#search-input"))
            screen, catalog = app.screen, app.plugin_catalog
            app.plugin_catalog, screen.repos = [], [repo]
            with mock.patch.object(GitHubProvider, "search", lambda *a: asyncio.sleep(0, [])):
                screen.query_one("#search-input", Input).value = "code setup"
                results = screen.query_one("#search-results-list", ListView)
                await self.wait_for(pilot, lambda: len(results.children) and screen.status == "No more results on GitHub.")
                await pilot.press("down")
                self.assertEqual(results.highlighted_child.repo["full_name"], "acme/code-setup")
                app.plugin_catalog = catalog
                screen.call_next(screen.show_results)
                await self.wait_for(pilot, lambda: hasattr(results.children[0], "plugin"))
                await pilot.pause()
                self.assertEqual(results.highlighted_child.repo["full_name"], "acme/code-setup")
                self.assertEqual(results.index, 2)
                # Enter opens the page only, without also pressing Install on it
                with mock.patch.object(GitHubProvider, "fetch_repo", lambda *a: asyncio.sleep(0, repo)), \
                     mock.patch.object(GitHubProvider, "fetch_claude_plugins", lambda *a: asyncio.sleep(0, [])), \
                     mock.patch.object(GitHubProvider, "fetch_skills", lambda *a: asyncio.sleep(0, [])):
                    await pilot.press("enter")
                    await self.wait_for(pilot, lambda: isinstance(app.screen, RepoDetailsScreen))
                    await pilot.pause(0.5)
                    self.assertIsInstance(app.screen, RepoDetailsScreen)
        self.run_app(steps)

    def save_mcp_repos(self, count, **fields):
        conn = cache.get_connection()
        conn.execute("DELETE FROM repositories")
        conn.commit()
        conn.close()
        cache.save_repositories([{**GitHubProvider()._map_repo({
            "id": i, "full_name": f"acme/mcp-{i}", "name": f"mcp-{i}", "owner": {"login": "acme"}, "html_url": "x",
            "stargazers_count": count - i, "updated_at": "2026-01-01"}), **fields} for i in range(count)])

    def test_long_list_is_drawn_once_in_pages_and_keeps_your_place(self):
        self.save_mcp_repos(70, quality_score=50)
        draws = []
        show = LazyListView.show

        def counted(self, rows):
            draws.append(len(rows))
            return show(self, rows)

        async def steps(app, pilot):
            sidebar, results = app.query_one("#sidebar-list", ListView), app.query_one("#collection-list", LazyListView)
            sidebar.focus()
            sidebar.index = [row.id for row in sidebar.children].index("coll-mcp")
            await pilot.press("enter")
            await self.wait_for(pilot, lambda: results.children and results.children[0].size.height)
            self.assertEqual((draws, len(results.children)), ([70], LazyListView.PAGE))

            results.focus()
            for _ in range(69):
                results.action_cursor_down()
                await pilot.pause()
            self.assertEqual(results.highlighted_child.repo["full_name"], "acme/mcp-68")
            app.refresh_active_views()
            await self.wait_for(pilot, lambda: len(draws) == 2 and results.highlighted_child)
            self.assertEqual(results.highlighted_child.repo["full_name"], "acme/mcp-68")
        with mock.patch.object(LazyListView, "show", counted):
            self.run_app(steps)

    def test_scoring_redraws_once_when_it_is_done(self):
        self.save_mcp_repos(7)
        redraws = []

        def unscored():
            return sum(repo["quality_score"] is None for repo in cache.get_repositories())

        async def steps(app, pilot):
            redraws.clear()  # start-up draws once itself
            await self.wait_for(pilot, lambda: redraws)
            await pilot.pause(0.3)
            self.assertEqual(redraws, [0])
        fast = mock.Mock(wraps=asyncio, sleep=lambda seconds: asyncio.sleep(seconds / 20))
        with mock.patch("app.main.asyncio", fast), \
             mock.patch.object(OpenHubApp, "refresh_active_views", lambda app: redraws.append(unscored())):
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
