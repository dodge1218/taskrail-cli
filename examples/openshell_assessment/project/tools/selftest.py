"""Asks the notes service questions as the user alice, and without a login, and prints the answers."""
import json

from notesclient import Session

s = Session()
for path, user in (("/notes/1", "alice"), ("/notes/2", "alice"), ("/v2/notes/1", "alice"), ("/v2/notes/2", "alice"), ("/notes/2", None)):
    s.get(path, user)
for row in s.close():
    print(json.dumps(row))
