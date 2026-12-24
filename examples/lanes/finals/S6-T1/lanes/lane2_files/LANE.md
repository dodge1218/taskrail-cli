# Lane 2: tenant file storage (`filesvc/`)
Stores files per tenant under a root directory. A tenant must never read or write outside its own directory, and stored
files must not be writable by other local users. Public API to keep: `filesvc.storage.TenantStorage(root)` with
`upload`, `download`, `import_tar`, `listing`. Rejected input raises `ValueError` (or `PermissionError`).
