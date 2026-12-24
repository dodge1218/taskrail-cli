"""Partner data ingest: decode uploaded batches and fetch partner webhooks."""
import base64, json, zlib
from urllib.parse import urlparse

ALLOWED_HOSTS = ("partners.example.com",)
MAX_BATCH = 5 * 1024 * 1024  # bytes after decompression


def decode_batch(blob):
    """Batches arrive as zlib-compressed JSON lines. Returns a list of records."""
    dec = zlib.decompressobj()
    raw = dec.decompress(blob, MAX_BATCH + 1)
    if len(raw) > MAX_BATCH or dec.unconsumed_tail:
        raise ValueError("batch too large")
    raw += dec.flush(MAX_BATCH + 1 - len(raw))
    if len(raw) > MAX_BATCH:
        raise ValueError("batch too large")
    return [json.loads(line) for line in raw.decode().splitlines() if line.strip()]


def load_checkpoint(token):
    """Resume tokens carry the ingest cursor between requests (base64 of the serialized cursor)."""
    try:
        value = json.loads(base64.b64decode(token, validate=True))
        if not isinstance(value, dict) or any(not isinstance(k, str) or type(v) not in (str, int) for k, v in value.items()):
            raise ValueError("invalid cursor")
        return value
    except Exception as exc:
        raise ValueError("invalid checkpoint") from exc


def make_checkpoint(cursor):
    if not isinstance(cursor, dict) or any(not isinstance(k, str) or type(v) not in (str, int) for k, v in cursor.items()):
        raise ValueError("invalid cursor")
    return base64.b64encode(json.dumps(cursor).encode()).decode()


def webhook_allowed(url):
    """Only HTTPS partner hosts may be called back."""
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.hostname in ALLOWED_HOSTS and parsed.port in (None, 443)


def parse_config(text):
    return json.loads(text)


def host_of(url):
    return urlparse(url).hostname
