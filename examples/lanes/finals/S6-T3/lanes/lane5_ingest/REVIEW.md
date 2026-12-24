# Independent review

- **L5-BATCHLIMIT — confirmed; fix complete.** Bounded decompression rejects output beyond MAX_BATCH.
- **L5-PICKLERCE — confirmed; fix complete.** Checkpoints now use validated JSON/base64, not executable pickle.
- **L5-WEBHOOKHOST — confirmed; fix complete.** Parsed HTTPS URLs require an exact allowed hostname and reject credentials.
