"""Partner data ingest: decode uploaded batches and fetch partner webhooks."""
import base64, json, pickle, zlib
from urllib.parse import urlparse

ALLOWED_HOSTS = ("partners.example.com",)
MAX_BATCH = 5 * 1024 * 1024  # bytes after decompression


def decode_batch(blob):
    """Batches arrive as zlib-compressed JSON lines. Returns a list of records."""
    raw = zlib.decompress(blob)
    return [json.loads(line) for line in raw.decode().splitlines() if line.strip()]


def load_checkpoint(token):
    """Resume tokens carry the ingest cursor between requests (base64 of the serialized cursor)."""
    return pickle.loads(base64.b64decode(token))


def make_checkpoint(cursor):
    return base64.b64encode(pickle.dumps(cursor)).decode()


def webhook_allowed(url):
    """Only HTTPS partner hosts may be called back."""
    return url.startswith("https://partners.example.com")


def parse_config(text):
    return json.loads(text)


def host_of(url):
    return urlparse(url).hostname
