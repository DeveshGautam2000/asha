"""Passwords are kept as slow, salted hashes (scrypt), never as typed."""

from hashlib import scrypt
from hmac import compare_digest
from secrets import token_bytes

COST = {"n": 2**14, "r": 8, "p": 1}  # about a third of a second on a slow PC


def hash_password(password: str) -> str:
    salt = token_bytes(16)
    return f"{salt.hex()}${scrypt(password.encode(), salt=salt, **COST).hex()}"


def matches(password: str, password_hash: str) -> bool:
    salt, expected = (bytes.fromhex(part) for part in password_hash.split("$"))
    return compare_digest(scrypt(password.encode(), salt=salt, **COST), expected)


NO_PASSWORD = hash_password(token_bytes(16).hex())  # checked for unknown emails, so they take as long as known ones
