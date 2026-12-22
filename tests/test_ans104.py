"""ANS-104 checks against an item produced by the arbundles npm package (public parts only)."""
import base64
import json
import os

import pytest

from subnetlint import ans104

pytest.importorskip("cryptography")
FIX = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "ans104_arbundles.json")))


def test_deep_hash_matches_arbundles():
    got = ans104.deep_hash([b"a", [b"b", b""], b""]).hex()
    assert got == FIX["deephash_nested"]["hex"]


def test_signing_message_and_item_layout_match_arbundles():
    raw = base64.b64decode(FIX["item_b64"])
    data = base64.b64decode(FIX["data_b64"])
    tags = [(t["name"], t["value"]) for t in FIX["tags"]]
    it = ans104.parse_item(raw)
    assert it["id"] == FIX["id"] and it["tags"] == tags and it["data"] == data
    assert ans104.avro_tags(tags) == it["tags_raw"]
    assert ans104.signing_message(it["owner"], it["tags_raw"], data).hex() == FIX["signature_message_hex"]
    # rebuilding with arbundles' own signature reproduces its bytes exactly
    assert ans104.assemble(it["owner"], it["signature"], it["tags_raw"], len(tags), data) == raw
    assert ans104.owner_bytes(FIX["public_jwk"]) == it["owner"]
    assert ans104.item_size(tags, len(data)) == len(raw)


def test_arbundles_signature_verifies_and_tampering_fails():
    raw = base64.b64decode(FIX["item_b64"])
    assert ans104.verify_item(raw)
    bad = bytearray(raw)
    bad[-1] ^= 1
    assert not ans104.verify_item(bytes(bad))


def test_our_signature_roundtrip(tmp_path):
    jwk = ans104.generate_jwk()
    iid, raw = ans104.sign_item(jwk, b"hello", [("Content-Type", "text/plain")])
    it = ans104.parse_item(raw)
    assert it["id"] == iid and it["data"] == b"hello" and ans104.verify_item(raw)
    assert len(ans104.address(jwk)) == 43
