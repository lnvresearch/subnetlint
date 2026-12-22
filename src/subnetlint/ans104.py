"""ANS-104 data items (Arweave bundles), signature type 1 (RSA-PSS SHA-256, 4096-bit).

Everything except signing and signature checking uses only the standard library.
Signing needs the optional extra ``pip install "subnetlint[arweave]"`` (the ``cryptography`` package).
"""
from __future__ import annotations

import base64
import hashlib
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

SIG_TYPE = 1
SIG_LEN = 512
OWNER_LEN = 512
SALT_LEN = 32
KEY_BITS = 4096

Tags = Sequence[Tuple[str, str]]
Chunk = Union[bytes, List[Any]]


class MissingCrypto(RuntimeError):
    pass


def _crypto():
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
    except ImportError:
        raise MissingCrypto('signing needs the optional "cryptography" package: pip install "subnetlint[arweave]"')
    return hashes, padding, rsa


# ----------------------------------------------------------------- encoding ---
def b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64url_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _zigzag(n: int) -> bytes:
    n = (n << 1) ^ (n >> 63)
    out = bytearray()
    while n > 0x7F:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def avro_tags(tags: Tags) -> bytes:
    """Avro encoding of an array of {name: bytes, value: bytes}; empty for no tags."""
    if not tags:
        return b""
    out = bytearray(_zigzag(len(tags)))
    for k, v in tags:
        for part in (k.encode(), v.encode()):
            out += _zigzag(len(part)) + part
    out += _zigzag(0)
    return bytes(out)


def parse_avro_tags(b: bytes) -> List[Tuple[str, str]]:
    pos = 0

    def long() -> int:
        nonlocal pos
        n = shift = 0
        while True:
            c = b[pos]
            pos += 1
            n |= (c & 0x7F) << shift
            if not c & 0x80:
                return (n >> 1) ^ -(n & 1)
            shift += 7

    def blob() -> str:
        nonlocal pos
        n = long()
        s = b[pos:pos + n]
        pos += n
        return s.decode()

    tags: List[Tuple[str, str]] = []
    if not b:
        return tags
    while True:
        count = long()
        if count == 0:
            return tags
        for _ in range(count):
            tags.append((blob(), blob()))


def deep_hash(data: Chunk) -> bytes:
    """Arweave deepHash with SHA-384."""
    if isinstance(data, (bytes, bytearray)):
        tag = hashlib.sha384(b"blob" + str(len(data)).encode()).digest()
        return hashlib.sha384(tag + hashlib.sha384(bytes(data)).digest()).digest()
    acc = hashlib.sha384(b"list" + str(len(data)).encode()).digest()
    for c in data:
        acc = hashlib.sha384(acc + deep_hash(c)).digest()
    return acc


def signing_message(owner: bytes, tags_raw: bytes, data: bytes) -> bytes:
    return deep_hash([b"dataitem", b"1", str(SIG_TYPE).encode(), owner, b"", b"", tags_raw, data])


def assemble(owner: bytes, signature: bytes, tags_raw: bytes, ntags: int, data: bytes) -> bytes:
    if len(owner) != OWNER_LEN or len(signature) != SIG_LEN:
        raise ValueError("owner and signature must be 512 bytes")
    return (SIG_TYPE.to_bytes(2, "little") + signature + owner + b"\x00\x00"
            + ntags.to_bytes(8, "little") + len(tags_raw).to_bytes(8, "little") + tags_raw + data)


def item_size(tags: Tags, data_len: int) -> int:
    return 2 + SIG_LEN + OWNER_LEN + 2 + 16 + len(avro_tags(tags)) + data_len


def item_id(signature: bytes) -> str:
    return b64url(hashlib.sha256(signature).digest())


def parse_item(raw: bytes) -> Dict[str, Any]:
    if int.from_bytes(raw[:2], "little") != SIG_TYPE:
        raise ValueError("not a signature type 1 data item")
    sig, owner = raw[2:2 + SIG_LEN], raw[2 + SIG_LEN:2 + SIG_LEN + OWNER_LEN]
    p = 2 + SIG_LEN + OWNER_LEN
    if raw[p] or raw[p + 1]:
        raise ValueError("target/anchor not supported")
    p += 2
    n, tlen = int.from_bytes(raw[p:p + 8], "little"), int.from_bytes(raw[p + 8:p + 16], "little")
    tags_raw = raw[p + 16:p + 16 + tlen]
    tags = parse_avro_tags(tags_raw)
    if len(tags) != n:
        raise ValueError("tag count mismatch")
    return {"id": item_id(sig), "signature": sig, "owner": owner, "tags_raw": tags_raw,
            "tags": tags, "data": raw[p + 16 + tlen:]}


# ------------------------------------------------------------------ signing ---
def owner_bytes(jwk: Dict[str, str]) -> bytes:
    n = b64url_decode(jwk["n"])
    if len(n) != OWNER_LEN:
        raise ValueError("expected a 4096-bit RSA key")
    return n


def address(jwk: Dict[str, str]) -> str:
    return b64url(hashlib.sha256(owner_bytes(jwk)).digest())


def generate_jwk() -> Dict[str, str]:
    _, _, rsa = _crypto()
    key = rsa.generate_private_key(65537, KEY_BITS)
    nums = key.private_numbers()
    pub = nums.public_numbers

    def enc(i: int) -> str:
        return b64url(i.to_bytes((i.bit_length() + 7) // 8, "big"))

    return {"kty": "RSA", "e": enc(pub.e), "n": enc(pub.n), "d": enc(nums.d), "p": enc(nums.p),
            "q": enc(nums.q), "dp": enc(nums.dmp1), "dq": enc(nums.dmq1), "qi": enc(nums.iqmp)}


def _private_key(jwk: Dict[str, str]):
    _, _, rsa = _crypto()
    i = lambda k: int.from_bytes(b64url_decode(jwk[k]), "big")  # noqa: E731
    pub = rsa.RSAPublicNumbers(i("e"), i("n"))
    return rsa.RSAPrivateNumbers(i("p"), i("q"), i("d"), i("dp"), i("dq"), i("qi"), pub).private_key()


def sign_item(jwk: Dict[str, str], data: bytes, tags: Tags) -> Tuple[str, bytes]:
    """Return (id, raw item bytes). The item is re-verified before it is returned."""
    hashes, padding, _ = _crypto()
    owner, tags_raw = owner_bytes(jwk), avro_tags(tags)
    msg = signing_message(owner, tags_raw, data)
    sig = _private_key(jwk).sign(msg, padding.PSS(padding.MGF1(hashes.SHA256()), SALT_LEN), hashes.SHA256())
    raw = assemble(owner, sig, tags_raw, len(tags), data)
    if not verify_item(raw):
        raise RuntimeError("signature self-check failed")
    return item_id(sig), raw


def verify_item(raw: bytes, public_n: Optional[bytes] = None) -> bool:
    hashes, padding, rsa = _crypto()
    it = parse_item(raw)
    owner = public_n or it["owner"]
    pub = rsa.RSAPublicNumbers(65537, int.from_bytes(owner, "big")).public_key()
    try:
        pub.verify(it["signature"], signing_message(it["owner"], it["tags_raw"], it["data"]),
                   padding.PSS(padding.MGF1(hashes.SHA256()), SALT_LEN), hashes.SHA256())
    except Exception:
        return False
    return True
