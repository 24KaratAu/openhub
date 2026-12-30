"""Lists and manages Claude Code plugins through the `claude plugin` CLI."""
import asyncio
import json
import logging
import re
import shutil
from typing import AsyncGenerator

from app.cache import log_history

logger = logging.getLogger("opencode-hub.claude_plugins")

# Names come from a third-party marketplace.json, so one like "--config" must not reach the CLI as an option
PLUGIN_NAME_RE = re.compile(r"[A-Za-z0-9][\w.-]*")


async def _start(args: list[str], cwd: str | None = None, stderr=asyncio.subprocess.STDOUT):
    # stdin is closed so a prompt fails instead of hanging the app
    return await asyncio.create_subprocess_exec(
        shutil.which("claude") or "claude", "plugin", *args, cwd=cwd,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=stderr)


async def _list_json(*flags: str):
    process = await _start(["list", "--json", *flags], stderr=asyncio.subprocess.PIPE)
    out, err = await process.communicate()
    if process.returncode != 0:
        raise RuntimeError(err.decode(errors="replace").strip() or f"exit code {process.returncode}")
    return json.loads(out)


async def list_plugins() -> list[dict]:
    """Returns installed plugins, without the ones built into Claude Code. Raises if the CLI fails."""
    if not shutil.which("claude"):
        return []
    return [p for p in await _list_json() if not p["id"].endswith("@builtin")]


async def plugin_catalog() -> list[dict]:
    """Returns the plugins of every marketplace Claude Code knows, most installed first, each with a
    lowercase "text" to search. Installed ones have "installed" set. Raises if the CLI fails."""
    if not shutil.which("claude"):
        return []
    data = await _list_json("--available")
    installed = {p["id"].rsplit("@", 1)[0]: p for p in data["installed"] if not p["id"].endswith("@builtin")}
    catalog = {("", name): {"name": name, "id": p["id"], "description": "", "installed": p, "text": p["id"].lower()}
               for name, p in installed.items()}
    for p in sorted(data["available"], key=lambda p: -(p.get("installCount") or 0)):
        name, description = p["name"], p.get("description") or ""
        # Two plugins of one name would share their command names, so the installed one is enough
        if name in installed or not PLUGIN_NAME_RE.fullmatch(name):
            continue
        # Marketplaces list each other's plugins: keep the most installed copy, findable by either marketplace
        entry = catalog.setdefault((name, description), {
            "name": name, "id": p["pluginId"], "description": description, "installed": None,
            "url": p["source"].get("url") if isinstance(p.get("source"), dict) else None,
            "text": f"{name} {description}".lower()})
        entry["text"] += " " + p["marketplaceName"].lower()
    return list(catalog.values())


def search_catalog(catalog: list[dict], query: str) -> list[dict]:
    """Returns the plugins matching every word of query, name matches first."""
    words = query.lower().replace("-", " ").split()

    def name_rank(plugin: dict) -> int:
        name = plugin["name"].lower().replace("-", " ")
        return 0 if name == " ".join(words) else 1 if all(w in name for w in words) else 2
    return sorted((p for p in catalog if words and all(w in p["text"] for w in words)), key=name_rank)


def parse_marketplace(text: str) -> list[dict]:
    """Returns the installable plugins ({id, name, description}) in a marketplace.json."""
    try:
        marketplace = json.loads(text)
        plugins = marketplace["plugins"]
        return [{"id": f"{p['name']}@{marketplace['name']}", "name": p["name"], "description": str(p.get("description") or "")}
                for p in plugins if PLUGIN_NAME_RE.fullmatch(p["name"])]
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        logger.warning(f"Unreadable marketplace.json: {e}")
        return []


async def run_steps(slug: str, action: str, steps: list[list[str]], cwd: str | None = None) -> AsyncGenerator[str, None]:
    """Runs `claude plugin` commands in order, streaming output. Stops at the first failure and logs the result."""
    for args in steps:
        command = "claude plugin " + " ".join(args)
        yield f"[EXEC] {command}"
        try:
            process = await _start(args, cwd)
        except OSError as e:
            log_history(slug, "failed", f"{command}: {e}")
            yield f"[FAIL] Could not run Claude Code: {e}"
            return
        async for line in process.stdout:
            yield f"      {line.decode(errors='replace').rstrip()}"
        if await process.wait() != 0:
            log_history(slug, "failed", f"{command} (exit code {process.returncode})")
            yield f"[FAIL] Exit code {process.returncode}."
            return
    log_history(slug, action, command)
    yield "[SUCCESS] Done. Restart Claude Code to apply the change."


def install_known_plugin(plugin_id: str):
    """Installs a plugin@marketplace from a marketplace Claude Code already has."""
    return run_steps(plugin_id, "installed", [["install", plugin_id]])


def install_plugin(name: str, repo_slug: str):
    return run_steps(f"{name} ({repo_slug})", "installed", [["install", name, "--marketplace", repo_slug]])


def manage_plugin(plugin: dict, action: str):
    """action is update, enable, disable or uninstall. Applies to the scope the plugin is installed in."""
    plugin_id = plugin["id"]
    steps = [[action, plugin_id, "--scope", plugin["scope"]]]
    if action == "update":
        # The new version is only visible once the marketplace copy is refreshed
        steps.insert(0, ["marketplace", "update", plugin_id.rsplit("@", 1)[1]])
    done = {"update": "updated", "enable": "enabled", "disable": "disabled", "uninstall": "removed"}[action]
    return run_steps(plugin_id, done, steps, cwd=plugin.get("projectPath"))
