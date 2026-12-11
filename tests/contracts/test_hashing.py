"""stable_hash：确定性、跨进程稳定。"""

import hashlib

from aimud.contracts.hashing import stable_hash


def test_matches_independent_sha256() -> None:
    expected = int.from_bytes(hashlib.sha256(b"a|1").digest()[:8], "big")
    assert stable_hash("a", 1) == expected


def test_known_literals() -> None:
    assert stable_hash("a", 1) == 16088270529115459560
    assert stable_hash(20261211, "greedy", 0, "p") == 11263111945761843656
    assert stable_hash(42, "CP_well") == 16759851666775795376


def test_int_equals_str() -> None:
    assert stable_hash(1) == stable_hash("1")
    assert stable_hash(20261211, "x") == stable_hash("20261211", "x")


def test_range_and_order() -> None:
    assert 0 <= stable_hash("x", "y", 3) < 2**64
    assert stable_hash("a", "b") != stable_hash("b", "a")


def test_no_args_is_empty_string_hash() -> None:
    assert stable_hash() == int.from_bytes(hashlib.sha256(b"").digest()[:8], "big")
    assert stable_hash() == stable_hash("")


def test_utf8() -> None:
    expected = int.from_bytes(hashlib.sha256("档|7".encode()).digest()[:8], "big")
    assert stable_hash("档", 7) == expected
