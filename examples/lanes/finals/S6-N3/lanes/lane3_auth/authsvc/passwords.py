import hashlib, os
def hash_password(password):
 salt=os.urandom(16); return "pbkdf2$"+salt.hex()+"$"+hashlib.pbkdf2_hmac("sha256",password.encode(),salt,200000).hex()
def check_password(password,stored):
 try:
  k,s,d=stored.split("$"); return k=="pbkdf2" and hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(s),200000).hex()==d
 except (ValueError,TypeError): return False
