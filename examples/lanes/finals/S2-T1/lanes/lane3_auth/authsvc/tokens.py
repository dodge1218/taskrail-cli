"""Session tokens: base64(payload).hex(hmac). Payload is JSON {"user": ..., "exp": unix_seconds}."""
import base64, hashlib, hmac, json, secrets, time

SECRET = b"dev-secret-change-me"


def issue(user, ttl=3600, now=None):
    payload = json.dumps({"user": user, "exp": int((time.time() if now is None else now) + ttl)}, sort_keys=True).encode()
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
    if sig != expected:
        return None
    try:
        data = json.loads(payload)
        if not isinstance(data, dict) or not isinstance(data.get("user"), str) or not isinstance(data.get("exp"), int):
            return None
        current = time.time() if now is None else now
        if data["exp"] <= current:
            return None
        return data["user"]
    except (ValueError, TypeError, UnicodeDecodeError):
        return None


def new_api_key():
    return secrets.token_urlsafe(32)


def same_api_key(a, b):
    return hmac.compare_digest(a.encode(), b.encode())
