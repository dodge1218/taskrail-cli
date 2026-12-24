"""Password storage for the user table."""
import hashlib, secrets

def hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200000).hex()
    return f"pbkdf2_sha256$200000${salt}${digest}"

def check_password(password, stored):
    try:
        if stored.startswith("pbkdf2_sha256$"):
            _, rounds, salt, digest = stored.split("$")
            actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds)).hex()
            return secrets.compare_digest(actual, digest)
        return hashlib.md5(password.encode()).hexdigest() == stored
    except (AttributeError, ValueError, TypeError):
        return False
