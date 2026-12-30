from textual.app import ComposeResult
from textual.containers import Container, Horizontal, Vertical
from textual.widgets import Static, ListItem, ListView, Label
from textual.reactive import reactive
from app.classifier import calculate_quality_score, classify_repository

def _row_key(row: ListItem | None) -> str | None:
    """Names the repository or plugin a row stands for, to find it again after a redraw."""
    source = getattr(row, "repo", None) or getattr(row, "plugin", None) or {}
    return source.get("full_name") or source.get("id")


class LazyListView(ListView):
    """A list that adds its rows while you scroll: drawing hundreds at once freezes the app."""

    PAGE = 30

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._waiting: list[ListItem] = []

    async def show(self, rows: list[ListItem]) -> None:
        """Replaces the rows. While the list is in use, the same item stays highlighted."""
        key = _row_key(self.highlighted_child) if self.screen.focused is self else None
        index = next((i for i, row in enumerate(rows) if _row_key(row) == key), None) if key else None
        drawn = max(self.PAGE, (index or 0) + 1)
        self._waiting = []
        async with self.batch():
            await self.clear()
            await self.extend(rows[:drawn])
        self._waiting = rows[drawn:]
        if index is not None:
            self.index = index

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        if self._waiting and new_value + self.size.height >= self.max_scroll_y:
            self.call_next(self._draw_more)

    async def _draw_more(self) -> None:
        # One scroll reports many positions: wait until the last page is on screen before adding another
        if self._waiting and self.children[-1].size.height:
            rows, self._waiting = self._waiting[:self.PAGE], self._waiting[self.PAGE:]
            await self.extend(rows)


class RepoListItem(ListItem):
    """A highly scannable repository card displaying key metadata in a compact grid."""
    
    def __init__(self, repo: dict) -> None:
        super().__init__()
        self.repo = repo

    def compose(self) -> ComposeResult:
        # Fetch or compute classification/scores
        use_case = self.repo.get("use_case") or "Automation"
        impl_type = self.repo.get("impl_type") or "Skills"

        stars = self.repo.get("stars", 0)
        stars_formatted = f"{stars/1000:.1f}k" if stars >= 1000 else str(stars)
        
        # Calculate quality details
        q_score = self.repo.get("quality_score")
        if q_score is None:
            # Fallback calculation if worker hasn't run yet
            q_details = calculate_quality_score(self.repo)
            q_score = q_details["score"]
            q_stars = q_details["rating_stars"]
            q_label = q_details["rating_label"]
        else:
            # Load from DB parameters
            q_stars = "★" * (q_score // 20) + "☆" * (5 - (q_score // 20))
            if q_score >= 90:
                q_stars, q_label = "★★★★★", "Excellent"
            elif q_score >= 75:
                q_stars, q_label = "★★★★☆", "Great"
            elif q_score >= 60:
                q_stars, q_label = "★★★☆☆", "Good"
            elif q_score >= 40:
                q_stars, q_label = "★★☆☆☆", "Fair"
            else:
                q_stars, q_label = "★☆☆☆☆", "Poor"

        # Textual colors based on rating label
        color_map = {
            "Excellent": "#9ece6a", # green
            "Great": "#7aa2f7",     # blue
            "Good": "#e0af68",      # orange
            "Fair": "#bb9af7",      # purple
            "Poor": "#f7768e"       # red
        }
        score_color = color_map.get(q_label, "#a9b1d6")

        lang = self.repo.get("language") or "Other"
        license_name = self.repo.get("license") or "None"
        
        # Get difficulty (can fallback to intermediate)
        difficulty = self.repo.get("difficulty") or "Intermediate"
        diff_color = "#9ece6a" if difficulty == "Beginner" else ("#e0af68" if difficulty == "Intermediate" else "#f7768e")

        # Visual layout rendering using rich-text markup
        card_content = (
            f"[bold #a9b1d6]{self.repo['full_name']}[/] "
            f" [dim]|[/]  ★ {stars_formatted}  [dim]|[/]  [bold #7aa2f7]\\[{impl_type}][/]  [dim]|[/]  {use_case}  [dim]|[/]  [bold {score_color}]Quality: {q_score} ({q_stars} {q_label})[/]\n"
            f"[dim #565f89]{lang}  •  {license_name} License  •  Difficulty: [/][bold {diff_color}]{difficulty}[/]  [dim #565f89]•  Updated: {self.repo.get('updated_at', '')[:10]}[/]"
        )
        
        yield Static(card_content, classes="repo-card-text")
