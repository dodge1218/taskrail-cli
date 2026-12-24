"""Password storage using salted PBKDF2."""
import hashlib, secrets, hmac
def hash_password(password):
 salt=secrets.token_bytes(16); digest=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,200000)
 return "pbkdf2_sha256$200000$"+salt.hex()+"$"+digest.hex()
def check_password(password,stored):
 try:
  algo,n,salt,digest=stored.split("$"); return algo=="pbkdf2_sha256" and hmac.compare_digest(hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),int(n)).hex(),digest)
 except (ValueError,TypeError,AttributeError): return False
