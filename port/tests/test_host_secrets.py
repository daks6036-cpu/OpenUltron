"""API key handling: generation, storage permissions, fingerprints."""

from __future__ import annotations

import os
import stat

import pytest

from ultron_unix.host import secrets as keys


def test_generated_keys_are_long_prefixed_and_unique():
    first, second = keys.generate_api_key(), keys.generate_api_key()
    assert first.startswith(keys.KEY_PREFIX)
    assert len(first) >= 40
    assert first != second


def test_fingerprint_is_stable_and_never_the_key():
    key = keys.generate_api_key()
    printed = keys.fingerprint(key)
    assert printed == keys.fingerprint(key)
    assert key not in printed
    assert printed.startswith("sha256:")
    assert keys.fingerprint("") == "none"


def test_write_key_file_is_owner_only(tmp_path):
    path = tmp_path / "api-key"
    keys.write_key_file(path, "k" * 40)
    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600
    assert path.read_text(encoding="utf-8").strip() == "k" * 40
    assert keys.safe_mode(path) is True


def test_write_key_file_refuses_to_clobber_without_force(tmp_path):
    path = tmp_path / "api-key"
    keys.write_key_file(path, "first")
    with pytest.raises(keys.KeyError_):
        keys.write_key_file(path, "second")
    keys.write_key_file(path, "second", force=True)
    assert path.read_text(encoding="utf-8").strip() == "second"


def test_read_key_file_refuses_group_or_world_readable(tmp_path):
    path = tmp_path / "api-key"
    keys.write_key_file(path, "secret-value")
    os.chmod(path, 0o644)
    with pytest.raises(keys.KeyError_) as error:
        keys.read_key_file(path)
    assert "chmod 600" in str(error.value)


def test_read_key_file_missing_is_empty_not_an_error(tmp_path):
    assert keys.read_key_file(tmp_path / "nope") == ""


def test_symlinked_key_is_rejected(tmp_path):
    real = tmp_path / "real-key"
    real.write_text("secret-value", encoding="utf-8")
    os.chmod(real, 0o600)
    link = tmp_path / "api-key"
    link.symlink_to(real)
    with pytest.raises(keys.KeyError_):
        keys.read_key_file(link)


def test_constant_time_compare():
    assert keys.constant_time_equal("abc", "abc") is True
    assert keys.constant_time_equal("abc", "abd") is False
    assert keys.constant_time_equal("abc", "abcd") is False


def test_load_key_material_prefers_explicit_key(tmp_path):
    stored = keys.write_key_file(tmp_path / "api-key", "from-file")
    material = keys.load_key_material(explicit_key="from-env", key_file=stored)
    assert (material.key, material.source) == ("from-env", "env")


def test_load_key_material_falls_back_to_file(tmp_path):
    strong = keys.generate_api_key()
    stored = keys.write_key_file(tmp_path / "api-key", strong)
    material = keys.load_key_material(key_file=stored)
    assert (material.key, material.source) == (strong, "file")
    assert material.strong_enough() is True
    assert keys.load_key_material(key_file=tmp_path / "absent").source == "none"
