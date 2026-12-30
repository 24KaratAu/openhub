import math
import asyncio
import logging
from textual.app import ComposeResult
from textual.screen import ModalScreen
from textual.containers import Vertical, ScrollableContainer
from textual.widgets import Input, ListView, ListItem, Label, Static
from textual.markup import escape
from rapidfuzz import fuzz
from app.widgets import RepoListItem
from app.cache import get_repositories
from app.claude_plugins import plugin_catalog, search_catalog
from app.screens.details import RepoDetailsScreen

logger = logging.getLogger("opencode-hub.search")

MAX_PLUGINS = 5

def _normalize_word(w: str) -> str:
    w = w.lower()
    if w.endswith("s") and len(w) > 3:
        w = w[:-1]
    return w

class SearchScreen(ModalScreen):
    """A Spotlight-style modal search bar overlaying the active workspace."""

    def compose(self) -> ComposeResult:
        yield Vertical(
            Input(placeholder="Search skills, plugins, agents, MCP servers...", id="search-input"),
            ListView(id="search-results-list"),
            id="spotlight-dialog"
        )

    def on_mount(self) -> None:
        self.repos = get_repositories()
        self._remote_fetched_for = set()
        self._debounce_timer = None
        self.status = None
        self.query_one("#search-input", Input).focus()
        asyncio.create_task(self.load_plugins())

    async def load_plugins(self) -> None:
        """Refreshes the Claude Code plugin list; until then the one from the last search is used."""
        try:
            self.app.plugin_catalog = await plugin_catalog()
        except Exception as e:
            logger.warning(f"Could not list available Claude Code plugins: {e}")
            return
        if self.is_attached:
            self.call_next(self.show_results)

    async def show_results(self) -> None:
        """Draws plugins, then repositories, then the status line for the typed query."""
        query = self.query_one("#search-input", Input).value.strip()
        results_list = self.query_one("#search-results-list", ListView)
        selected = results_list.highlighted_child if results_list.has_focus else None
        await results_list.clear()
        if len(query) < 2:
            return
        items = []
        plugins = search_catalog(self.app.plugin_catalog, query)
        for plugin in plugins[:MAX_PLUGINS]:
            detail = "Installed: press Enter to manage it" if plugin["installed"] else plugin["description"]
            item = ListItem(Static(f"[bold #9ece6a]\\[Plugin] {escape(plugin['name'])}[/]  [dim]|[/]  "
                                   f"[#e0af68]{escape(plugin['id'].rsplit('@', 1)[1])}[/]"), Label(detail, markup=False))
            item.plugin = plugin
            items.append(item)
        if len(plugins) > MAX_PLUGINS:
            items.append(ListItem(Label(f"{len(plugins) - MAX_PLUGINS} more plugins match. Type more words to narrow it down.")))
        for repo, _ in self._local_search(query)[:100]:
            items.append(RepoListItem(repo))
        if self.status or not items:
            items.append(ListItem(Label(self.status or "No results found.")))
        await results_list.extend(items)

        # Late results must not move the highlight to another item
        if selected:
            for index, item in enumerate(items):
                if any(getattr(selected, a, None) and getattr(item, a, {}).get(k) == getattr(selected, a)[k]
                       for a, k in (("plugin", "name"), ("repo", "full_name"))):
                    results_list.index = index
                    break

    async def on_input_changed(self, event: Input.Changed) -> None:
        query = event.value.strip()
        fetch = len(query) >= 3 and query not in self._remote_fetched_for
        self.status = "Searching GitHub for more..." if fetch else None
        await self.show_results()

        # Cancel any previous debounced remote search timer
        if self._debounce_timer is not None:
            self._debounce_timer.cancel()

        # Schedule debounced remote GitHub search if not fetched yet
        if fetch:
            # Debounce by 350ms to prevent flooding GitHub API on keystrokes
            self._debounce_timer = asyncio.get_event_loop().call_later(
                0.35, lambda q=query: asyncio.create_task(self._fetch_remote_and_refresh(q))
            )

    def _local_search(self, query: str) -> list:
        """Run token-matching and fuzzy search against locally cached repositories."""
        matched = []
        query_tokens = [_normalize_word(w) for w in query.split() if len(w) > 1]
        
        for repo in self.repos:
            full_text = f"{repo['name']} {repo['owner']} {repo.get('description', '')} {' '.join(repo.get('tags', []))} {repo.get('use_case', '')} {repo.get('impl_type', '')}".lower()
            full_tokens = [_normalize_word(w) for w in full_text.split()]
            
            # 1. Calculate token overlap ratio
            matched_tokens = sum(1 for qt in query_tokens if any(qt in ft for ft in full_tokens))
            overlap_ratio = matched_tokens / len(query_tokens) if query_tokens else 0
            
            # 2. Fuzzy score using token_set_ratio
            fuzzy_score = fuzz.token_set_ratio(query, full_text)
            
            # 3. Base composite score
            score = (overlap_ratio * 75) + (fuzzy_score * 0.25)
            
            # 4. Exact name / token boost
            name_text = f"{repo['name']} {repo['owner']}".lower()
            if query_tokens and all(qt in name_text for qt in query_tokens):
                score += 35
                
            # 5. Stargazer popularity boost
            stars = repo.get("stars", 0)
            if stars > 0:
                score += math.log10(stars) * 2

            if score > 35 or overlap_ratio > 0.4:
                matched.append((repo, score))

        matched.sort(key=lambda x: x[1], reverse=True)
        return matched

    async def _fetch_remote_and_refresh(self, query: str) -> None:
        """Fetch results from GitHub API and merge into local cache, then re-render."""
        if query in self._remote_fetched_for:
            return
        self._remote_fetched_for.add(query)

        from app.client import GitHubProvider
        from app.cache import save_repositories, get_repositories

        rate_limited = False
        try:
            provider = GitHubProvider()
            remote_repos = await provider.search(query)
            rate_limited = provider.rate_limited
            await provider.close()
        except Exception:
            remote_repos = []

        if rate_limited:
            # Allow a retry once the limit resets, and tell the user why GitHub results are missing
            from app.client import RATE_LIMIT_HINT
            self._remote_fetched_for.discard(query)
            status = (f"GitHub search is rate-limited, showing cached results only. "
                      f"Retype in a minute, or {RATE_LIMIT_HINT}.")
        else:
            status = None if remote_repos else "No more results on GitHub."
        if remote_repos:
            save_repositories(remote_repos)
            self.repos = get_repositories()

        # Re-render if this is still the typed query
        if self.is_attached and self.query_one("#search-input", Input).value.strip() == query:
            self.status = status
            self.call_next(self.show_results)

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Pressing Enter on an item opens the details screen."""
        item = event.item
        if item and hasattr(item, "repo"):
            self.app.pop_screen()
            self.app.push_screen(RepoDetailsScreen(item.repo["full_name"]))
        elif item and hasattr(item, "plugin"):
            self.app.pop_screen()
            # Run by the app: a dialog opened from here would report back to this closed screen
            if item.plugin["installed"]:
                self.app.call_next(self.app.manage_claude_plugin, item.plugin["installed"])
            else:
                self.app.call_next(self.app.install_claude_plugin, item.plugin)

    def on_key(self, event) -> None:
        input_widget = self.query_one("#search-input", Input)
        results_list = self.query_one("#search-results-list", ListView)

        if event.key == "escape":
            self.app.pop_screen()
        elif event.key == "down" and input_widget.has_focus:
            # Otherwise the list also handles this key and skips the first result
            event.prevent_default()
            event.stop()
            results_list.focus()
            if results_list.children:
                results_list.index = 0
        elif event.key == "up" and results_list.has_focus and results_list.index == 0:
            input_widget.focus()
