from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.markup import escape
from textual.screen import ModalScreen
from textual.widgets import Button, Label, ListItem, ListView, Static


class PluginInstallScreen(ModalScreen[str]):
    """Lets the user pick which plugin of a Claude Code marketplace repo to install."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, repo_slug: str, plugins: list[dict]) -> None:
        super().__init__()
        self.repo_slug = repo_slug
        self.plugins = plugins

    def compose(self) -> ComposeResult:
        with Vertical(id="spotlight-dialog"):
            yield Label("Install Claude Code Plugin", id="confirm-title")
            yield Static(f"[bold #7aa2f7]Source:[/] {escape(self.repo_slug)}\n"
                         "[bold #e0af68]Plugins can run code on your computer. Only install ones you trust.[/]\n"
                         "Enter: install the selected plugin  •  Esc: cancel", id="confirm-body")
            with ListView(id="plugin-choices"):
                for plugin in self.plugins:
                    yield ListItem(Static(f"{plugin['name']}\n{plugin['description']}", markup=False))

    def on_mount(self) -> None:
        self.query_one("#plugin-choices", ListView).focus()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        event.stop()
        self.dismiss(self.plugins[event.list_view.index]["name"])

    def action_cancel(self) -> None:
        self.dismiss("")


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
