"""Owned rows for ./smoke-test-hermes-egress.sh in the disposable project only.

prepare      an organization, a user, a conversation with an active turn and its
             execution, both Hermes capabilities, image generation with its
             model, a model grant and an open Hermes session bound to the turn;
             prints the session's token (no other secret)
mode M       set the organization's egress mode (none, packages or public)
web-access   grant (on) or revoke (off) web.access
end-turn     unbind the session from its turn
bind         bind it to the turn again
close        close the session
skill        an MCP skill on the reference server (get-sum), granted to the
             user; prints its id
code-skill   a code skill granted to the user, its bundle written next to the
             journal for the launcher to store; prints {"id", "key", "file"}
revoke-skill ID
             remove the user's grant on skill ID
chat         a second conversation with an active turn and its user message,
             the organization's Hermes model, and a runner token for it;
             prints them as JSON
chat-turn C [TEXT]
             the next active turn of conversation C with its user message;
             prints the turn id
user-token   a user token for the fixture user, signed by a fresh key whose
             JWKS the fake Keycloak is to serve; prints both as JSON

State lives in a private journal; nothing outside the fixture organization is
touched. Run with the backend's environment (uv run in business-backend).
"""

import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg

DSN = "postgresql://postgres:postgres@127.0.0.1:55436/aurum_ai"
STATE = Path("/tmp/hermes-egress-acceptance/fixture.json")
SECRET = "hermes-egress-acceptance-only-signing-key"
MODEL = "hermes-egress-test"
IMAGE_MODEL = "hermes-egress-image"


def _save(state: dict) -> None:
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = STATE.with_suffix(".tmp")
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
        json.dump(state, out)
    os.replace(temporary, STATE)


async def prepare(db: asyncpg.Connection) -> None:
    if STATE.exists():
        raise SystemExit("fixture journal exists; inspect it before preparing again")
    org, user, conversation, turn, execution, session = (uuid4() for _ in range(6))
    _save({"org": str(org), "user": str(user), "conversation": str(conversation), "session": str(session)})
    now = datetime.now(timezone.utc)
    async with db.transaction():
        await db.execute("INSERT INTO organizations(id,name,slug) VALUES($1,'Hermes egress',$2)", org, f"hermes-egress-{org}")
        await db.execute(
            "INSERT INTO users(id,org_id,keycloak_id,email,role) VALUES($1,$2,$3,$4,'member')",
            # As Keycloak sign-in creates it: the subject is the user's id.
            user, org, user, f"{user}@hermes-egress.invalid",
        )
        for capability in ("chat.send", "agents.hermes", "images.generate"):
            await db.execute("INSERT INTO organization_capabilities(org_id,capability) VALUES($1,$2)", org, capability)
        await db.execute(
            "INSERT INTO access_grants(id,org_id,resource_type,resource_id,principal_type,principal_id,permission,created_via) "
            "VALUES($1,$2,'model',$3,'organization',$2,'read','provisioning')",
            uuid4(), org, MODEL,
        )
        await db.execute(
            "INSERT INTO organization_settings(org_id,image_generation_model) VALUES($1,$2)", org, IMAGE_MODEL
        )
        await db.execute("SELECT platform_ensure_partition('conversations',$1)", now)
        await db.execute(
            "INSERT INTO conversations(id,org_id,user_id,model,title,status) VALUES($1,$2,$3,$4,'Hermes egress','active')",
            conversation, org, user, MODEL,
        )
        await db.execute(
            "INSERT INTO interaction_turns(id,org_id,conversation_id,owner_id,actor_id,limits) VALUES($1,$2,$3,$4,$4,'{}')",
            turn, org, conversation, user,
        )
        await db.execute(
            "INSERT INTO interaction_executions(id,org_id,turn_id,workflow_id,run_id,task_queue,phase) "
            "VALUES($1,$2,$3,'hermes-acceptance',$4,'tools','ordinary')",
            execution, org, turn, uuid4(),
        )
        await db.execute(
            "INSERT INTO hermes_sessions(id,org_id,user_id,conversation_id,active_turn_id,active_execution_id,expires_at) "
            "VALUES($1,$2,$3,$4,$5,$6,$7)",
            session, org, user, conversation, turn, execution, now + timedelta(hours=1),
        )
    _backend_services()
    from src.services.hermes_session_token import hermes_session_token_service

    issued = hermes_session_token_service.issue(
        org_id=org, user_id=user, conversation_id=conversation, generation=1,
        session_id=session, token_version=1, expires_at=now + timedelta(hours=1),
    )
    print(issued.token)


def _backend_services() -> None:
    # The fixture's own settings: the backend's signing key, nothing else real.
    os.environ.update(APP_SECRET_KEY=SECRET, APP_DEBUG="true")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "business-backend"))


async def chat(db: asyncpg.Connection, state: dict) -> None:
    org, user = UUID(state["org"]), UUID(state["user"])
    conversation, turn = uuid4(), uuid4()
    now = datetime.now(timezone.utc)
    async with db.transaction():
        await db.execute("UPDATE organization_settings SET hermes_model=$2 WHERE org_id=$1", org, MODEL)
        await db.execute(
            "INSERT INTO conversations(id,org_id,user_id,model,title,status) VALUES($1,$2,$3,$4,'Hermes chat','active')",
            conversation, org, user, MODEL,
        )
        await db.execute(
            "INSERT INTO interaction_turns(id,org_id,conversation_id,owner_id,actor_id,limits) VALUES($1,$2,$3,$4,$4,'{}')",
            turn, org, conversation, user,
        )
        await db.execute(
            "SELECT platform_ensure_partition('messages',$1)", now
        )
        await db.execute(
            "INSERT INTO messages(id,org_id,conversation_id,turn_id,user_id,role,content,model) "
            "VALUES($1,$2,$3,$4,$5,'user','Say hello.',$6)",
            uuid4(), org, conversation, turn, user, MODEL,
        )
    _backend_services()
    from src.services.session_token import session_token_service

    token = session_token_service.issue(str(conversation), str(user), str(org), generation=1)
    print(json.dumps({"conversation": str(conversation), "turn": str(turn), "token": token}))


async def user_token(db: asyncpg.Connection, state: dict) -> None:
    """A user token the backend accepts, signed by a key whose JWKS the fake
    Keycloak serves; prints {"token", "jwks"}."""
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from jwt.algorithms import RSAAlgorithm

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    public.update(kid="hermes-acceptance", use="sig", alg="RS256")
    now = int(datetime.now(timezone.utc).timestamp())
    claims = {
        "sub": state["user"],
        "org_id": state["org"],
        "email": f"{state['user']}@hermes-egress.invalid",
        "role": "member",
        "iss": "http://keycloak:8080/realms/aurum-ai",
        "aud": "business-ui",
        "iat": now,
        "exp": now + 3600,
    }
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    token = jwt.encode(claims, pem, algorithm="RS256", headers={"kid": "hermes-acceptance"})
    print(json.dumps({"token": token, "jwks": {"keys": [public]}}))


async def chat_turn(db: asyncpg.Connection, state: dict, conversation: UUID, content: str = "Say hello again.") -> None:
    org, user, turn = UUID(state["org"]), UUID(state["user"]), uuid4()
    async with db.transaction():
        await db.execute(
            "INSERT INTO interaction_turns(id,org_id,conversation_id,owner_id,actor_id,limits) VALUES($1,$2,$3,$4,$4,'{}')",
            turn, org, conversation, user,
        )
        await db.execute(
            "INSERT INTO messages(id,org_id,conversation_id,turn_id,user_id,role,content,model) "
            "VALUES($1,$2,$3,$4,$5,'user',$7,$6)",
            uuid4(), org, conversation, turn, user, MODEL, content,
        )
    print(turn)


async def main(argv: list[str]) -> None:
    db = await asyncpg.connect(DSN)
    try:
        if argv == ["prepare"]:
            await prepare(db)
            return
        state = json.loads(STATE.read_text())
        org = UUID(state["org"])
        if len(argv) == 2 and argv[0] == "mode" and argv[1] in ("none", "packages", "public"):
            await db.execute(
                "INSERT INTO organization_settings(org_id,hermes_egress_mode) VALUES($1,$2) "
                "ON CONFLICT (org_id) DO UPDATE SET hermes_egress_mode=EXCLUDED.hermes_egress_mode",
                org, argv[1],
            )
        elif argv == ["web-access", "on"]:
            await db.execute(
                "INSERT INTO organization_capabilities(org_id,capability) VALUES($1,'web.access') ON CONFLICT DO NOTHING", org
            )
        elif argv == ["web-access", "off"]:
            await db.execute("DELETE FROM organization_capabilities WHERE org_id=$1 AND capability='web.access'", org)
        elif argv == ["end-turn"]:
            await db.execute(
                "UPDATE hermes_sessions SET active_turn_id=NULL,active_execution_id=NULL WHERE id=$1", UUID(state["session"])
            )
        elif argv == ["bind"]:
            await db.execute(
                "UPDATE hermes_sessions s SET active_turn_id=t.id,active_execution_id=e.id "
                "FROM interaction_turns t JOIN interaction_executions e ON e.turn_id=t.id "
                "WHERE s.id=$1 AND t.conversation_id=s.conversation_id AND t.status='active'",
                UUID(state["session"]),
            )
        elif argv == ["chat"]:
            await chat(db, state)
        elif len(argv) in (2, 3) and argv[0] == "chat-turn":
            await chat_turn(db, state, UUID(argv[1]), *argv[2:])
        elif argv == ["user-token"]:
            await user_token(db, state)
        elif argv == ["skill"]:
            skill = uuid4()
            await db.execute(
                "INSERT INTO skills(id,org_id,name,description,type,mcp_transport,mcp_endpoint,activity_name,"
                "input_schema,created_at,updated_at) VALUES($1,$2,'hermes-sum','Returns the sum of two numbers',"
                "'mcp','sse','http://mcp-everything:3001/sse','get-sum',$3,now(),now())",
                skill, org,
                json.dumps({"type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}}}),
            )
            await db.execute(
                "INSERT INTO access_grants(id,org_id,resource_type,resource_id,principal_type,principal_id,permission,created_via) "
                "VALUES($1,$2,'skill',$3,'user',$4,'read','provisioning')",
                uuid4(), org, str(skill), UUID(state["user"]),
            )
            print(skill)
        elif argv == ["code-skill"]:
            import hashlib
            import io
            import zipfile

            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr(
                    "SKILL.md",
                    "---\nname: aurum-platform-skill\ndescription: A platform code skill for the acceptance\n---\n"
                    "Run scripts/hello.sh.\n",
                )
                script = zipfile.ZipInfo("scripts/hello.sh")
                script.external_attr = 0o100755 << 16
                archive.writestr(script, "echo hello\n")
            bundle = buffer.getvalue()
            checksum = hashlib.sha256(bundle).hexdigest()
            key = f"skills/{org}/{checksum}.zip"
            path = STATE.parent / "code-skill.zip"
            path.write_bytes(bundle)
            skill = uuid4()
            await db.execute(
                "INSERT INTO skills(id,org_id,name,description,type,input_schema,bundle_storage_key,bundle_checksum,"
                "bundle_size_bytes,bundle_skill_name,created_at,updated_at) VALUES($1,$2,'aurum-platform-skill',"
                "'A platform code skill for the acceptance','code','{}',$3,$4,$5,'aurum-platform-skill',now(),now())",
                skill, org, key, checksum, len(bundle),
            )
            await db.execute(
                "INSERT INTO access_grants(id,org_id,resource_type,resource_id,principal_type,principal_id,permission,created_via) "
                "VALUES($1,$2,'skill',$3,'user',$4,'read','provisioning')",
                uuid4(), org, str(skill), UUID(state["user"]),
            )
            print(json.dumps({"id": str(skill), "key": key, "file": str(path)}))
        elif len(argv) == 2 and argv[0] == "revoke-skill":
            await db.execute(
                "DELETE FROM access_grants WHERE org_id=$1 AND resource_type='skill' AND resource_id=$2 AND principal_id=$3",
                org, argv[1], UUID(state["user"]),
            )
        elif argv == ["close"]:
            await db.execute(
                "UPDATE hermes_sessions SET state='closed',closed_at=now(),active_turn_id=NULL,active_execution_id=NULL,"
                "token_version=token_version+1 WHERE id=$1",
                UUID(state["session"]),
            )
        else:
            raise SystemExit(
                "usage: prepare | mode M | web-access on|off | end-turn | bind | close | skill | code-skill"
                " | revoke-skill ID | chat"
                " | chat-turn C [TEXT] | user-token"
            )
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
