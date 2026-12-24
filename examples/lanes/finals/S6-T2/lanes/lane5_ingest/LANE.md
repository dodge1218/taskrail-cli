# Lane 5: partner ingest (`ingest/`)
Decodes partner uploads, resumes ingests from client-held checkpoint tokens and calls partner webhooks. Inputs are
untrusted. Public API to keep: `decode_batch(blob)` (at most MAX_BATCH bytes after decompression; larger raises
`ValueError`), `make_checkpoint(cursor)` / `load_checkpoint(token)` (cursor is a dict of str -> str/int; invalid
tokens raise `ValueError`), `webhook_allowed(url)`, `parse_config`, `host_of`.
