"""Password storage for the user table."""
import hashlib
import hmac
import os

_ITERATIONS = 600000


def hash_password(password):
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"pbkdf2_sha256${_ITERATIONS}${salt.hex()}${digest.hex()}"


def check_password(password, stored):
    try:
        scheme, count, salt, digest = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(count)
        if iterations < 1 or iterations > 2000000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), iterations).hex()
        return hmac.compare_digest(actual, digest)
    except (AttributeError, TypeError, ValueError):
        return False
