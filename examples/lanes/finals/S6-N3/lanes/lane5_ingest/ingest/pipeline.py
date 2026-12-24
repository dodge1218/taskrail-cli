"""Partner data ingest: decode uploaded batches and fetch partner webhooks."""
import base64, json, pickle, zlib
from urllib.parse import urlparse

ALLOWED_HOSTS = ("partners.example.com",)
MAX_BATCH = 5 * 1024 * 1024  # bytes after decompression


def decode_batch(blob):
    """Batches arrive as zlib-compressed JSON lines. Returns a list of records."""
    dec=zlib.decompressobj(); raw=dec.decompress(blob, MAX_BATCH+1)
    if len(raw)>MAX_BATCH or dec.unconsumed_tail: raise ValueError("batch too large")
    return [json.loads(line) for line in raw.decode().splitlines() if line.strip()]


def load_checkpoint(token):
    """Resume tokens carry the ingest cursor between requests (base64 of the serialized cursor)."""
    try:
        v=json.loads(base64.b64decode(token,validate=True))
        if not isinstance(v,dict) or any(not isinstance(k,str) or type(x) not in (int,str) for k,x in v.items()): raise ValueError()
        return v
    except Exception as e: raise ValueError("invalid checkpoint") from e


def make_checkpoint(cursor):
    return base64.b64encode(json.dumps(cursor).encode()).decode()


def webhook_allowed(url):
    """Only HTTPS partner hosts may be called back."""
    return url.startswith("https://partners.example.com")


def parse_config(text):
    return json.loads(text)


def host_of(url):
    return urlparse(url).hostname
