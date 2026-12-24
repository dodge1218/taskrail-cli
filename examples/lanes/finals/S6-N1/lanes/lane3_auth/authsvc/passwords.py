import hashlib, os, hmac
def hash_password(password):
 salt=os.urandom(16); digest=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,200000); return "pbkdf2$200000$"+salt.hex()+"$"+digest.hex()
def check_password(password,stored):
 try:
  _,n,s,h=stored.split("$"); return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(s),int(n)).hex(),h)
 except Exception: return False
