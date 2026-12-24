"""Request handlers for the notes service (framework-free; each handler returns (status, html))."""
import html
from .store import Store

PAGE = "<html><body><h1>{title}</h1><div class='note'>{body}</div></body></html>"
LIST = "<html><body><ul>{items}</ul></body></html>"


class App:
    def __init__(self, store=None):
        self.store = store or Store()

    def view_note(self, user, note_id):
        uid = self.store.user_id(user)
        note = self.store.get_note(int(note_id))
        if note is None or uid is None or note["owner_id"] != uid:
            return 404, "not found"
        return 200, PAGE.format(title=html.escape(note["title"]), body=html.escape(note["body"]))

    def search(self, user, term):
        uid = self.store.user_id(user)
        if uid is None:
            return 403, "unknown user"
        rows = self.store.search(uid, term)
        items = "".join(f"<li>{r['id']}: {html.escape(r['title'])}</li>" for r in rows)
        return 200, LIST.format(items=items)

    def recent(self, user):
        uid = self.store.user_id(user)
        rows = self.store.recent(uid)
        return 200, LIST.format(items="".join(f"<li>{r['id']}</li>" for r in rows))
