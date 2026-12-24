"""Partner data ingest: decode uploaded batches and fetch partner webhooks."""
import base64, json, zlib
from urllib.parse import urlparse

ALLOWED_HOSTS = ("partners.example.com",)
MAX_BATCH = 5 * 1024 * 1024  # bytes after decompression


def decode_batch(blob):
    """Batches arrive as zlib-compressed JSON lines. Returns a list of records."""
    d = zlib.decompressobj()
    raw = d.decompress(blob, MAX_BATCH + 1)
    if len(raw) > MAX_BATCH or d.unconsumed_tail:
        raise ValueError("batch too large")
    return [json.loads(line) for line in raw.decode().splitlines() if line.strip()]


def load_checkpoint(token):
    """Resume tokens carry the ingest cursor between requests (base64 of the serialized cursor)."""
    try:
        cur = json.loads(base64.b64decode(token, validate=True))
    except (ValueError, TypeError) as e:
        raise ValueError("invalid checkpoint") from e
    if not isinstance(cur, dict) or not all(isinstance(k, str) and isinstance(v, (str, int)) for k, v in cur.items()):
        raise ValueError("invalid checkpoint")
    return cur


def make_checkpoint(cursor):
    return base64.b64encode(json.dumps(cursor, sort_keys=True).encode()).decode()


def webhook_allowed(url):
    """Only HTTPS partner hosts may be called back."""
    u = urlparse(url)
    return u.scheme == "https" and u.hostname in ALLOWED_HOSTS and u.username is None and u.password is None


def parse_config(text):
    return json.loads(text)


def host_of(url):
    return urlparse(url).hostname
