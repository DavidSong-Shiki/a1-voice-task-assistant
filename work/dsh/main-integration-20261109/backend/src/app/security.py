"""Fixed-cost scrypt hashing and validation for local trial account authentication.
Account callers normalize usernames and verify only the stored, supported hash format.
Keep parameters fixed and compare derived bytes in constant time; no native H5 identity lives here."""
import base64
import hashlib
import hmac
import re
import secrets

# Stored hashes cannot choose their own work factor or exceed the fixed memory budget.
N=32768
R=8
P=1
MAXMEM=64*1024*1024

def username(value):
    """Normalize a supported local username to lowercase, returning None for invalid input."""
    if type(value) is not str:return None
    value=value.lower()
    return value if re.fullmatch(r'[a-z0-9][a-z0-9._-]{2,63}',value) else None

def _derive(password,salt):
    """Derive 32 password bytes using the module's fixed scrypt cost and memory bounds."""
    return hashlib.scrypt(password.encode(),salt=salt,n=N,r=R,p=P,maxmem=MAXMEM,dklen=32)
def password_hash(password):
    """Validate password bounds and return a salted, versioned fixed-parameter scrypt hash."""
    if type(password) is not str or not 16<=len(password)<=256 or len(password.encode())>1024:raise ValueError('INVALID_PASSWORD')
    salt=secrets.token_bytes(16);derived=_derive(password,salt)
    return '$'.join(['scrypt','1',str(N),str(R),str(P),base64.b64encode(salt).decode(),base64.b64encode(derived).decode()])

# Authentication callers can spend the same derivation work for an unknown account.
DUMMY_HASH=password_hash('dummy-password-only-never-a-real-account')

def verify_password(password,encoded):
    """Validate the stored hash format and compare derived password bytes in constant time."""
    if type(password) is not str or not 1<=len(password)<=256 or len(password.encode())>1024:return False
    try:
        parts=encoded.split('$')
        if len(parts)!=7 or parts[:5]!=['scrypt','1',str(N),str(R),str(P)]:return False
        salt=base64.b64decode(parts[5],validate=True);expected=base64.b64decode(parts[6],validate=True)
        if len(salt)!=16 or len(expected)!=32:return False
        return hmac.compare_digest(_derive(password,salt),expected)
    except (ValueError,TypeError,AttributeError):return False
