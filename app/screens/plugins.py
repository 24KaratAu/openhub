from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.markup import escape
from textual.screen import ModalScreen
from textual.widgets import Button, Label, ListItem, ListView, Static


class PickInstallScreen(ModalScreen[dict]):
    """Lets the user pick which of a repo's plugins or skills ({name, description}) to install."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, kind: str, repo_slug: str, items: list[dict]) -> None:
        super().__init__()
        self.kind = kind
        self.repo_slug = repo_slug
        self.items = items

    def compose(self) -> ComposeResult:
        with Vertical(id="spotlight-dialog"):
            yield Label(f"Install {self.kind}", id="confirm-title")
            yield Static(f"[bold #7aa2f7]Source:[/] {escape(self.repo_slug)}\n"
                         "[bold #e0af68]It can make your AI agent run code on your computer. Only install what you trust.[/]\n"
                         "Enter: install the selected one  •  Esc: cancel", id="confirm-body")
            with ListView(id="install-choices"):
                for item in self.items:
                    yield ListItem(Static(f"{item['name']}\n{item['description']}", markup=False))

    def on_mount(self) -> None:
        self.query_one("#install-choices", ListView).focus()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        event.stop()
        self.dismiss(self.items[event.list_view.index])

    def action_cancel(self) -> None:
        self.dismiss(None)


class PluginManageScreen(ModalScreen[str]):
    """Shows an installed Claude Code plugin and returns the chosen action ("" if cancelled)."""

    BINDINGS = [
        ("u", "choose('update')", "Update"),
        ("t", "choose('toggle')", "Enable/Disable"),
        ("x", "choose('uninstall')", "Uninstall"),
        ("escape", "choose('')", "Back"),
    ]

    def __init__(self, plugin: dict) -> None:
        super().__init__()
        self.plugin = plugin
        self.toggle = "disable" if plugin["enabled"] else "enable"
        self.confirming_uninstall = False

    def compose(self) -> ComposeResult:
        p = self.plugin
        where = p["scope"] + (f" ({p['projectPath']})" if p.get("projectPath") else "")
        with Vertical(id="confirm-dialog"):
            yield Label(escape(p["id"]), id="confirm-title")
            yield Static(f"[bold #7aa2f7]Version:[/]   {escape(p['version'])}\n"
                         f"[bold #7aa2f7]Status:[/]    {'enabled' if p['enabled'] else 'disabled'}\n"
                         f"[bold #7aa2f7]Scope:[/]     {escape(where)}\n"
                         f"[bold #7aa2f7]Installed:[/] {(p.get('installedAt') or 'unknown')[:10]}", id="confirm-body")
            with Horizontal(classes="confirm-buttons"):
                yield Button("Update (U)", variant="success", id="btn-update")
                yield Button(f"{self.toggle.title()} (T)", variant="primary", id="btn-toggle")
                yield Button("Uninstall (X)", variant="error", id="btn-uninstall")

    def action_choose(self, action: str) -> None:
        if action == "uninstall" and not self.confirming_uninstall:
            self.confirming_uninstall = True
            self.query_one("#btn-uninstall", Button).label = "Really? (X)"
            return
        self.dismiss(self.toggle if action == "toggle" else action)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.action_choose(event.button.id.removeprefix("btn-"))
