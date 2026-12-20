"""API keys of LLM providers are sealed to their row and never readable without it."""

from uuid import uuid4

import pytest

from src.services.llm_provider_secrets import SecretUnreadable, open_secret, seal_secret

KEY = "k" * 40


def test_a_sealed_key_opens_for_its_own_row() -> None:
    org, provider = uuid4(), uuid4()
    sealed = seal_secret("sk-live-123", org, provider, key=KEY)
    assert "sk-live-123" not in sealed
    assert open_secret(sealed, org, provider, key=KEY) == "sk-live-123"


def test_sealing_twice_gives_different_ciphertexts() -> None:
    org, provider = uuid4(), uuid4()
    assert seal_secret("x", org, provider, key=KEY) != seal_secret("x", org, provider, key=KEY)


def test_a_ciphertext_copied_to_another_row_does_not_open() -> None:
    org, provider = uuid4(), uuid4()
    sealed = seal_secret("sk", org, provider, key=KEY)
    with pytest.raises(SecretUnreadable):
        open_secret(sealed, org, uuid4(), key=KEY)
    with pytest.raises(SecretUnreadable):
        open_secret(sealed, uuid4(), provider, key=KEY)


def test_another_application_key_does_not_open() -> None:
    org, provider = uuid4(), uuid4()
    sealed = seal_secret("sk", org, provider, key=KEY)
    with pytest.raises(SecretUnreadable):
        open_secret(sealed, org, provider, key="z" * 40)


def test_garbage_is_unreadable_not_a_crash() -> None:
    with pytest.raises(SecretUnreadable):
        open_secret("not-base64!", uuid4(), uuid4(), key=KEY)
