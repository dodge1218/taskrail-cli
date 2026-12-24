"""Session tokens: base64(payload).hex(hmac). Payload is JSON {"user": ..., "exp": unix_seconds}."""
import base64, hashlib, hmac, json, secrets, time

SECRET = b"dev-secret-change-me"


def issue(user, ttl=3600, now=None):
    payload = json.dumps({"user": user, "exp": int((now or time.time()) + ttl)}, sort_keys=True).encode()
    sig = hmac.new(SECRET, payload, hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(payload).decode() + "." + sig


def verify(token, now=None):
    """Return the user name for a valid token, else None."""
    try:
        b64, sig = token.rsplit(".", 1)
        payload = base64.urlsafe_b64decode(b64.encode())
    except (ValueError, TypeError):
        return None
    expected = hmac.new(SECRET, payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected): return None
    try:
        data = json.loads(payload)
        if not isinstance(data, dict) or not isinstance(data.get("user"), str) or data.get("exp", 0) <= int(now if now is not None else time.time()): return None
        return data["user"]
    except (ValueError, TypeError, json.JSONDecodeError): return None


def new_api_key():
    return secrets.token_urlsafe(32)


def same_api_key(a, b):
    return hmac.compare_digest(a.encode(), b.encode())
