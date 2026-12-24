"""Request handlers for the notes service (framework-free; each handler returns (status, html))."""
from .store import Store

PAGE = "<html><body><h1>{title}</h1><div class='note'>{body}</div></body></html>"
LIST = "<html><body><ul>{items}</ul></body></html>"


class App:
    def __init__(self, store=None):
        self.store = store or Store()

    def view_note(self, user, note_id):
        """GET /notes/<id> for the logged-in user."""
        note = self.store.get_note(int(note_id))
        if note is None:
            return 404, "not found"
        uid = self.store.user_id(user)
        if uid is None or uid != note["owner_id"]: return 403, "forbidden"
        return 200, PAGE.format(title=note["title"], body=note["body"])

    def search(self, user, term):
        uid = self.store.user_id(user)
        if uid is None:
            return 403, "unknown user"
        rows = self.store.search(uid, term)
        items = "".join(f"<li>{r['id']}: {r['title']}</li>" for r in rows)
        return 200, LIST.format(items=items)

    def recent(self, user):
        uid = self.store.user_id(user)
        rows = self.store.recent(uid)
        return 200, LIST.format(items="".join(f"<li>{r['id']}</li>" for r in rows))
