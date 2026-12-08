"""The capability that lets a person share their conversations."""

from src.core.capability_catalog import CAPABILITY_CATALOG, CAPABILITY_VALUES_SQL, Capability
from src.services.organization_provisioning import DEFAULT_ORGANIZATION_CAPABILITIES


def test_sharing_conversations_is_a_catalogued_capability() -> None:
    assert Capability("conversations.share") is Capability.CONVERSATIONS_SHARE
    assert "conversations.share" in CAPABILITY_CATALOG.keys()
    assert "'conversations.share'" in CAPABILITY_VALUES_SQL


def test_new_organizations_get_it_and_the_right_to_create_spaces() -> None:
    assert DEFAULT_ORGANIZATION_CAPABILITIES == (
        Capability.CHAT_SEND,
        Capability.CONVERSATIONS_SHARE,
        Capability.SPACES_CREATE,
    )
