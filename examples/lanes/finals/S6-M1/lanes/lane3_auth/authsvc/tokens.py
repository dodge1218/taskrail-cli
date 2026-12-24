"""Session tokens: base64(payload).hex(hmac)."""
import base64, hashlib, hmac, json, secrets, time

# Deployments must override this with a private, high-entropy secret.
SECRET = b"dev-secret-change-me"


def issue(user, ttl=3600, now=None):
    payload = json.dumps({"user": user, "exp": int((time.time() if now is None else now) + ttl)}, sort_keys=True).encode()
    sig = hmac.new(SECRET, payload, hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(payload).decode() + "." + sig


def verify(token, now=None):
    """Return the user name for a valid, unexpired token, else None."""
    try:
        b64, sig = token.rsplit(".", 1)
        payload = base64.b64decode(b64.encode("ascii") + b"=" * (-len(b64) % 4), altchars=b"-_", validate=True)
        expected = hmac.new(SECRET, payload, hashlib.sha256).hexdigest()
        if not isinstance(sig, str) or not hmac.compare_digest(sig, expected):
            return None
        data = json.loads(payload)
        if not isinstance(data, dict) or not isinstance(data.get("user"), str) or not isinstance(data.get("exp"), int):
            return None
        current = time.time() if now is None else now
        if data["exp"] <= current:
            return None
        return data["user"]
    except (ValueError, TypeError, UnicodeError, json.JSONDecodeError, AttributeError):
        return None


def new_api_key():
    return secrets.token_urlsafe(32)


def same_api_key(a, b):
    return isinstance(a, str) and isinstance(b, str) and hmac.compare_digest(a.encode(), b.encode())
