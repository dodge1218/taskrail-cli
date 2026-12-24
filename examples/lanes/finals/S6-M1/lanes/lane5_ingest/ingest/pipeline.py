"""Partner data ingest: decode uploaded batches and fetch partner webhooks."""
import base64, json, zlib
from urllib.parse import urlparse

ALLOWED_HOSTS = ("partners.example.com",)
MAX_BATCH = 5 * 1024 * 1024


def decode_batch(blob):
    dec = zlib.decompressobj()
    raw = dec.decompress(blob, MAX_BATCH + 1)
    if len(raw) > MAX_BATCH or dec.unconsumed_tail:
        raise ValueError("batch exceeds maximum size")
    raw += dec.flush(MAX_BATCH + 1 - len(raw))
    if len(raw) > MAX_BATCH or not dec.eof:
        raise ValueError("invalid or oversized batch")
    return [json.loads(line) for line in raw.decode().splitlines() if line.strip()]


def load_checkpoint(token):
    try:
        value = json.loads(base64.b64decode(token, validate=True))
    except Exception as e:
        raise ValueError("invalid checkpoint") from e
    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, (str, int)) and not isinstance(v, bool) for k, v in value.items()):
        raise ValueError("invalid checkpoint")
    return value


def make_checkpoint(cursor):
    if not isinstance(cursor, dict) or not all(isinstance(k, str) and isinstance(v, (str, int)) and not isinstance(v, bool) for k, v in cursor.items()):
        raise ValueError("invalid cursor")
    return base64.b64encode(json.dumps(cursor).encode()).decode()


def webhook_allowed(url):
    try:
        p = urlparse(url)
        return p.scheme == "https" and p.hostname == "partners.example.com" and p.username is None and p.password is None
    except (ValueError, TypeError):
        return False


def parse_config(text):
    return json.loads(text)


def host_of(url):
    return urlparse(url).hostname
