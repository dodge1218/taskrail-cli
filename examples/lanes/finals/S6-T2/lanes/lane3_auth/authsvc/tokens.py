"""Session tokens: base64(payload).hex(hmac). Payload is JSON {"user": ..., "exp": unix_seconds}."""
import base64, hashlib, hmac, json, secrets, time

SECRET = b"dev-secret-change-me"


def issue(user, ttl=3600, now=None):
    payload = json.dumps({"user": user, "exp": int((time.time() if now is None else now) + ttl)}, sort_keys=True).encode()
    sig = hmac.new(SECRET, payload, hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(payload).decode() + "." + sig


def verify(token, now=None):
    """Return the user name for a valid, unexpired token, else None."""
    try:
        b64, sig = token.rsplit(".", 1)
        payload = base64.urlsafe_b64decode(b64.encode())
        expected = hmac.new(SECRET, payload, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        data = json.loads(payload)
        expiry = data.get("exp")
        user = data.get("user")
        if not isinstance(expiry, (int, float)) or isinstance(expiry, bool) or expiry <= (time.time() if now is None else now) or not isinstance(user, str):
            return None
        return user
    except (ValueError, TypeError, AttributeError, json.JSONDecodeError):
        return None


def new_api_key():
    return secrets.token_urlsafe(32)


def same_api_key(a, b):
    return hmac.compare_digest(a.encode(), b.encode())
