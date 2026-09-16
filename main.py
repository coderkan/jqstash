"""TUI entry point."""
import json
import re

import pyperclip
from textual import work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import TextArea, ListView, ListItem, Label, Input, Footer, Header

from jq_runner import run_jq, JqError
from query_store import QueryStore, Query
from json_history import JsonHistoryStore, JsonHistoryEntry
from http_client import send_request, RequestError
from request_history import RequestHistoryStore, RequestHistoryEntry


_CTRL_CHARS = re.compile(r"\x1b\[[0-9;?]*[A-Za-z~]|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _sanitize(text: str) -> str:
    """Strip ANSI escape codes and non-printable control chars (keep \\n and \\t)."""
    return _CTRL_CHARS.sub("", text)


class JsonInputArea(TextArea):
    """TextArea that replaces all content on paste instead of inserting at cursor."""

    def on_paste(self, event) -> None:
        event.prevent_default()
        event.stop()
        sanitized = _sanitize(event.text)
        self.load_text(sanitized)
        self.app.call_after_refresh(self.app._format_json_input)
        self.app._remember_json(sanitized)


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
            event.stop()
            event.prevent_default()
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
            event.stop()
            event.prevent_default()
            self.dismiss(None)


class HistoryListItem(ListItem):
    def __init__(self, entry: JsonHistoryEntry, preview: str):
        super().__init__(Label(preview))
        self.entry = entry


class JsonHistoryModal(ModalScreen[str | None]):
    def __init__(self, entries: list[JsonHistoryEntry]):
        super().__init__()
        self.entries = entries

    def compose(self) -> ComposeResult:
        with Vertical(id="history_dialog"):
            yield Label("JSON HISTORY  [↑↓ browse | ENTER load | ESC cancel]")
            yield ListView(id="history_list")

    def on_mount(self) -> None:
        list_view = self.query_one("#history_list", ListView)
        if not self.entries:
            list_view.append(ListItem(Label("No history yet")))
            return
        for entry in self.entries:
            preview = " ".join(entry.text.split())[:80]
            list_view.append(HistoryListItem(entry, preview))
        list_view.index = 0

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        item = event.item
        self.dismiss(item.entry.text if isinstance(item, HistoryListItem) else None)

    def on_key(self, event) -> None:
        if event.key == "escape":
            event.stop()
            event.prevent_default()
            self.dismiss(None)


class RequestHistoryListItem(ListItem):
    def __init__(self, entry: RequestHistoryEntry):
        super().__init__(Label(f"{entry.method} {entry.url}"))
        self.entry = entry


class RequestModal(ModalScreen[tuple[str, str, str, str] | None]):
    def __init__(self, history: list[RequestHistoryEntry] | None = None):
        super().__init__()
        self.history = history or []

    def compose(self) -> ComposeResult:
        with Vertical(id="request_dialog"):
            yield Label("Send Request  [ENTER to send | ESC cancel]")
            yield Input(placeholder="GET", value="GET", id="req_method")
            yield Input(placeholder="https://api.example.com/...", id="req_url")
            yield Input(placeholder="Headers: Key: Value, Key2: Value2 (optional)", id="req_headers")
            yield Input(placeholder="Body: JSON payload (optional)", id="req_body")
            yield Label("RECENT REQUESTS  [↑↓ preview | ENTER send]")
            yield ListView(id="req_history_list")

    def on_mount(self) -> None:
        list_view = self.query_one("#req_history_list", ListView)
        if not self.history:
            list_view.append(ListItem(Label("No previous requests")))
            return
        for entry in self.history:
            list_view.append(RequestHistoryListItem(entry))
        list_view.index = 0

    def _fill_from(self, entry: RequestHistoryEntry) -> None:
        self.query_one("#req_method", Input).value = entry.method
        self.query_one("#req_url", Input).value = entry.url
        self.query_one("#req_headers", Input).value = entry.headers
        self.query_one("#req_body", Input).value = entry.body

    def _try_send(self, method: str, url: str, headers: str, body: str) -> None:
        method = (method or "GET").strip() or "GET"
        url = url.strip()
        if not url:
            self.notify("URL required", severity="error")
            return
        self.dismiss((method, url, headers.strip(), body.strip()))

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        if isinstance(event.item, RequestHistoryListItem):
            self._fill_from(event.item.entry)

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if isinstance(event.item, RequestHistoryListItem):
            entry = event.item.entry
            self._try_send(entry.method, entry.url, entry.headers, entry.body)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._try_send(
            self.query_one("#req_method", Input).value,
            self.query_one("#req_url", Input).value,
            self.query_one("#req_headers", Input).value,
            self.query_one("#req_body", Input).value,
        )

    def on_key(self, event) -> None:
        if event.key == "escape":
            event.stop()
            event.prevent_default()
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
    #history_dialog {
        width: 70; height: auto; border: thick $accent; padding: 1 2; background: $panel;
    }
    #history_list { height: 12; border: solid $primary; }
    #request_dialog {
        width: 70; height: auto; border: thick $accent; padding: 1 2; background: $panel;
    }
    #req_history_list { height: 8; border: solid $primary; }
    """

    BINDINGS = [
        ("ctrl+v", "paste_json", "Paste JSON"),
        ("ctrl+o", "load_file", "Load File"),
        ("ctrl+f", "format_json", "Format JSON"),
        ("ctrl+r", "show_history", "History"),
        ("ctrl+g", "show_request", "Send Request"),
        ("escape", "clear_or_quit", "Clear/Back"),
        ("n", "new_query", "New Query"),
        ("d", "delete_query", "Delete"),
        ("slash", "search", "Search"),
        ("ctrl+c", "copy_output", "Copy Output"),
        ("q", "quit_app", "Quit"),
    ]

    def __init__(self):
        super().__init__()
        self.store = QueryStore()
        self.json_history = JsonHistoryStore()
        self.request_history = RequestHistoryStore()
        self._filter_timer = None

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            with Vertical(id="left_pane"):
                yield Label("JSON INPUT  [CTRL+V paste | CTRL+O load | CTRL+F format | CTRL+R history | CTRL+G request | ESC clear]")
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
        sanitized = _sanitize(text)
        self.query_one("#json_input", JsonInputArea).load_text(sanitized)
        self._format_json_input()
        self._remember_json(sanitized)

    def _remember_json(self, text: str) -> None:
        self.json_history.add(text)

    def action_show_history(self) -> None:
        def handle(text: str | None) -> None:
            if text is None:
                return
            self.query_one("#json_input", JsonInputArea).load_text(text)
            self._format_json_input()

        self.push_screen(JsonHistoryModal(self.json_history.entries), handle)

    def action_show_request(self) -> None:
        def handle(result: tuple[str, str, str, str] | None) -> None:
            if result is None:
                return
            method, url, headers, body = result
            self.request_history.add(method, url, headers, body)
            self.notify(f"Sending {method} {url}...")
            self._send_request(method, url, headers, body)

        self.push_screen(RequestModal(self.request_history.entries), handle)

    @work(thread=True, exclusive=True)
    def _send_request(self, method: str, url: str, headers: str, body: str) -> None:
        try:
            result = send_request(method, url, headers, body)
        except RequestError as exc:
            self.call_from_thread(self.notify, f"Request failed: {exc}", severity="error")
            return
        self.call_from_thread(self._apply_request_result, result)

    def _apply_request_result(self, result) -> None:
        self.notify(f"HTTP {result.status_code}")
        json_input = self.query_one("#json_input", JsonInputArea)
        json_input.load_text(result.body)
        self._format_json_input()
        self._remember_json(result.body)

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
            self._remember_json(content)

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
        json_input.focus()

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
