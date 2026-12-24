# Lane 1: notes service (`notes/`)
A small multi-user notes web service. Users must only ever see their own notes. Handlers return `(status, html)`.
Public API to keep: `notes.web.App(store=None)` with `view_note(user, note_id)`, `search(user, term)`, `recent(user)`;
`notes.store.Store` methods as they are. Unknown or unauthorized access returns status 403 or 404.
