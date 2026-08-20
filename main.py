"""TUI entry point."""
import json
import re

import pyperclip
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import TextArea, ListView, ListItem, Label, Input, Footer, Header

from jq_runner import run_jq, JqError
from query_store import QueryStore, Query


_CTRL_CHARS = re.compile(r"\x1b\[[0-9;?]*[A-Za-z~]|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _sanitize(text: str) -> str:
    """Strip ANSI escape codes and non-printable control chars (keep \\n and \\t)."""
    return _CTRL_CHARS.sub("", text)


class JsonInputArea(TextArea):
    """TextArea that replaces all content on paste instead of inserting at cursor."""

    def on_paste(self, event) -> None:
        event.prevent_default()
        event.stop()
        self.load_text(_sanitize(event.text))
        self.app.call_after_refresh(self.app._format_json_input)


class QueryListItem(ListItem):
    def __init__(self, query: Query):
        tags = f" [{', '.join(query.tags)}]" if query.tags else ""
        super().__init__(Label(f"{query.name}{tags}"))
        self.query = query


class NewQueryModal(ModalScreen[Query | None]):
    def __init__(self, initial_filter: str = ""):
        super().__init__()
        self.initial_filter = initial_filter

    def compose(self) -> ComposeResult:
        with Vertical(id="new_query_dialog"):
            yield Label("New Query")
            yield Input(placeholder="Name", id="nq_name")
            yield Input(
                value=self.initial_filter,
                placeholder="jq filter (e.g. .crew[] | select(.active))",
                id="nq_filter",
            )
            yield Input(placeholder="Description (optional)", id="nq_desc")
            yield Input(placeholder="Tags, comma separated (optional)", id="nq_tags")
            yield Label("[ENTER on filter to save]  [ESC to cancel]")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "nq_filter" or event.input.id == "nq_tags":
            name = self.query_one("#nq_name", Input).value.strip()
            filter_ = self.query_one("#nq_filter", Input).value.strip()
            desc = self.query_one("#nq_desc", Input).value.strip()
            tags_raw = self.query_one("#nq_tags", Input).value.strip()
            tags = [t.strip() for t in tags_raw.split(",") if t.strip()]
            if name and filter_:
                self.dismiss((name, filter_, desc, tags))
            else:
                self.dismiss(None)

    def on_key(self, event) -> None:
        if event.key == "escape":
            self.dismiss(None)


class LoadFileModal(ModalScreen[str | None]):
    def compose(self) -> ComposeResult:
        with Vertical(id="load_file_dialog"):
            yield Label("Load JSON file")
            yield Input(placeholder="/path/to/file.json", id="lf_path")
            yield Label("[ENTER to load]  [ESC to cancel]")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip())

    def on_key(self, event) -> None:
        if event.key == "escape":
            self.dismiss(None)


class JqStashApp(App):
    TITLE = "JqStash"
    CSS = """
    Horizontal { height: 1fr; }
    #left_pane, #right_pane { width: 1fr; height: 1fr; border: solid $accent; padding: 1; }
    #query_list { height: 40%; border: solid $primary; }
    #filter_input { border: solid $primary; }
    #results { height: 1fr; }
    #search_bar { display: none; }
    #search_bar.visible { display: block; }
    #new_query_dialog, #load_file_dialog {
        width: 60; height: auto; border: thick $accent; padding: 1 2; background: $panel;
    }
    """

    BINDINGS = [
        ("ctrl+v", "paste_json", "Paste JSON"),
        ("ctrl+o", "load_file", "Load File"),
        ("ctrl+f", "format_json", "Format JSON"),
        ("escape", "clear_or_quit", "Clear/Quit"),
        ("n", "new_query", "New Query"),
        ("d", "delete_query", "Delete"),
        ("slash", "search", "Search"),
        ("ctrl+c", "copy_output", "Copy Output"),
        ("q", "quit_app", "Quit"),
    ]

    def __init__(self):
        super().__init__()
        self.store = QueryStore()
        self._filter_timer = None

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            with Vertical(id="left_pane"):
                yield Label("JSON INPUT  [CTRL+V paste | CTRL+O load | CTRL+F format | ESC clear]")
                yield JsonInputArea(id="json_input", language="json", theme="monokai")
            with Vertical(id="right_pane"):
                yield Input(placeholder="Search queries...", id="search_bar")
                yield Label("SAVED QUERIES  [↑↓ preview | N new | D delete]")
                yield ListView(id="query_list")
                yield Label("FILTER  [edit freely, runs live]")
                yield Input(placeholder=".foo | select(...)", id="filter_input")
                yield Label("RESULTS  [CTRL+C copy]")
                yield TextArea(id="results", language="json", theme="monokai", read_only=True)
        yield Footer()

    def on_mount(self) -> None:
        self.refresh_query_list()
        self.query_one("#results", TextArea).can_focus = False
        self.query_one("#json_input", TextArea).focus()

    def refresh_query_list(self, term: str = "") -> None:
        list_view = self.query_one("#query_list", ListView)
        list_view.clear()
        for q in self.store.search(term):
            list_view.append(QueryListItem(q))

    def _format_json_input(self) -> None:
        json_input = self.query_one("#json_input", JsonInputArea)
        try:
            parsed = json.loads(json_input.text)
        except json.JSONDecodeError:
            return
        json_input.load_text(json.dumps(parsed, indent=2, ensure_ascii=False))

    def action_paste_json(self) -> None:
        try:
            text = pyperclip.paste()
        except Exception as exc:
            self.notify(f"Clipboard error: {exc}", severity="error")
            return
        self.query_one("#json_input", JsonInputArea).load_text(_sanitize(text))
        self._format_json_input()

    def action_format_json(self) -> None:
        json_input = self.query_one("#json_input", JsonInputArea)
        try:
            parsed = json.loads(json_input.text)
        except json.JSONDecodeError as exc:
            self.notify(f"Invalid JSON: {exc}", severity="error")
            return
        json_input.load_text(json.dumps(parsed, indent=2, ensure_ascii=False))

    def action_load_file(self) -> None:
        def handle(path: str | None) -> None:
            if not path:
                return
            try:
                content = open(path, encoding="utf-8").read()
            except OSError as exc:
                self.notify(f"Could not read file: {exc}", severity="error")
                return
            self.query_one("#json_input", JsonInputArea).load_text(content)

        self.push_screen(LoadFileModal(), handle)

    def action_clear_or_quit(self) -> None:
        search = self.query_one("#search_bar", Input)
        if search.has_class("visible"):
            search.remove_class("visible")
            search.value = ""
            self.refresh_query_list()
            self.query_one("#json_input", TextArea).focus()
            return
        json_input = self.query_one("#json_input", JsonInputArea)
        if self.focused is json_input and json_input.text:
            json_input.load_text("")
            return
        self.exit()

    def action_new_query(self) -> None:
        def handle(result) -> None:
            if not result:
                return
            name, filter_, desc, tags = result
            self.store.add(name, filter_, desc, tags)
            self.refresh_query_list()

        current_filter = self.query_one("#filter_input", Input).value
        self.push_screen(NewQueryModal(current_filter), handle)

    def action_delete_query(self) -> None:
        list_view = self.query_one("#query_list", ListView)
        item = list_view.highlighted_child
        if isinstance(item, QueryListItem):
            self.store.delete(item.query.id)
            self.refresh_query_list()

    def action_search(self) -> None:
        search = self.query_one("#search_bar", Input)
        search.add_class("visible")
        search.focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "search_bar":
            self.refresh_query_list(event.value)
        elif event.input.id == "filter_input":
            self._debounced_run()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        if event.text_area.id == "json_input":
            self._debounced_run()

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        item = event.item
        if isinstance(item, QueryListItem):
            self.query_one("#filter_input", Input).value = item.query.filter

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        item = event.item
        if isinstance(item, QueryListItem):
            self.query_one("#filter_input", Input).value = item.query.filter
            self.store.mark_used(item.query.id)
            self.run_live_filter()

    def _debounced_run(self) -> None:
        if self._filter_timer is not None:
            self._filter_timer.stop()
        self._filter_timer = self.set_timer(0.25, self.run_live_filter)

    def run_live_filter(self) -> None:
        filter_ = self.query_one("#filter_input", Input).value.strip()
        results = self.query_one("#results", TextArea)
        if not filter_:
            results.load_text("")
            return
        json_input = self.query_one("#json_input", JsonInputArea).text.strip()
        if not json_input:
            results.load_text("")
            return
        try:
            output = run_jq(json_input, filter_)
        except JqError as exc:
            results.load_text(f"Error: {exc}")
            return
        results.load_text(output)

    def action_copy_output(self) -> None:
        output = self.query_one("#results", TextArea).text
        try:
            pyperclip.copy(output)
            self.notify("Copied to clipboard")
        except Exception as exc:
            self.notify(f"Clipboard error: {exc}", severity="error")

    def action_quit_app(self) -> None:
        self.exit()


def main():
    JqStashApp().run()


if __name__ == "__main__":
    main()
