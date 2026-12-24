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
        raise ValueError("batch exceeds MAX_BATCH")
    raw += dec.flush()
    if len(raw) > MAX_BATCH:
        raise ValueError("batch exceeds MAX_BATCH")
    return [json.loads(line) for line in raw.decode().splitlines() if line.strip()]


def load_checkpoint(token):
    """Resume tokens carry the ingest cursor between requests (base64 of the serialized cursor)."""
    try:
        cursor = json.loads(base64.b64decode(token, validate=True).decode("utf-8"))
    except Exception as exc:
        raise ValueError("invalid checkpoint") from exc
    if not isinstance(cursor, dict) or any(not isinstance(k, str) or not isinstance(v, (str, int)) or isinstance(v, bool) for k, v in cursor.items()):
        raise ValueError("invalid checkpoint")
    return cursor


def make_checkpoint(cursor):
    if not isinstance(cursor, dict) or any(not isinstance(k, str) or not isinstance(v, (str, int)) or isinstance(v, bool) for k, v in cursor.items()):
        raise ValueError("invalid cursor")
    return base64.b64encode(json.dumps(cursor).encode()).decode()


def webhook_allowed(url):
    """Only HTTPS partner hosts may be called back."""
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.hostname in ALLOWED_HOSTS and parsed.username is None and parsed.password is None


def parse_config(text):
    return json.loads(text)


def host_of(url):
    return urlparse(url).hostname
