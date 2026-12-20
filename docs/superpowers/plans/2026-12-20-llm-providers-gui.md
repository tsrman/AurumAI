# LLM providers and model settings in the Admin GUI

Status: in progress. Scope decided with the product owner:

- OpenAI-compatible providers only (base URL + API key), as in Open WebUI "Connections".
- The gateway from `.env` (`LLM_GATEWAY_URL`, `GATEWAY_API_KEY`) stays as the read-only
  **default provider**; providers added in the GUI sit next to it.
- Per model, an administrator can **hide** it (for any provider, including the `.env` gateway) and sets: a display name, common parameters (temperature,
  top_p, max_tokens, reasoning effort) and a system prompt.
- An organization administrator manages the providers of their organization. API keys are
  encrypted in the database and never returned by any API.

## No provider in `.env`

The default provider exists only when `GATEWAY_API_KEY` is set. Without it the platform
starts and works as usual: the default provider lists no models and is not an error, the
backend never calls it, and an organization with no providers sees an empty model list with
a prompt to add one in Models → Providers (not "gateway unavailable"). Deployment files
(compose, chart, `.env.example`) must not require the key. The development mock (DEBUG, no
key) applies only while no organization provider is configured.

## Model identity

Grants, defaults, agents and conversations store a **platform model id** as a string, so
the id scheme must not change for existing installations.

- A model of the default provider keeps its bare upstream id (`gpt-4o`).
- A model of an added provider is `<provider slug>/<upstream id>` (`openrouter/openai/gpt-4o`).
  The slug is unique per organization, lowercase `[a-z0-9-]`, and cannot be changed.
- The display name is a label only. It changes nothing that is stored.
- When an added provider's id equals a default-provider id, the default provider wins and
  the added model is not listed (a warning is logged).

## Tables (organization scoped, forced RLS)

- `llm_providers(id, org_id, slug, name, base_url, api_key_ciphertext, enabled, created_at, updated_at)`
- `llm_model_settings(org_id, model_id, display_name, temperature, top_p, max_tokens,
  reasoning_effort, system_prompt, hidden)`; the key is `(org_id, model_id)`, also for the default
  provider's models.

The key is sealed with AES-GCM under a key derived from `APP_SECRET_KEY` and the row's
organization and provider ids as associated data, so a ciphertext copied to another row does
not open.

## Outbound boundary

The backend calls an address an administrator typed in, so the address is checked on every
use, not only when saved:

- scheme `https` (or `http` only when `APP_LLM_PROVIDER_ALLOW_HTTP=true`);
- the host is resolved and every address must be public; loopback, private, link-local,
  multicast, reserved and the cloud metadata address are refused;
- operators who need a private address (vLLM or Ollama on the same network) list the host in
  `APP_LLM_PROVIDER_ALLOWED_HOSTS`; only listed hosts may resolve to a private address;
- no redirects are followed.

## Request path

`llm_client.stream_chat(request, org_id=...)` resolves the model for the organization, gets
`(base_url, api key, upstream id)`, applies the model's stored parameters only where the
request did not set them, prepends the model's system prompt, and posts to the provider.
The runner, RAG worker and Hermes keep calling the backend proxy; nothing outside the backend
learns a provider key.

## Catalog

One organization-aware catalog replaces the gateway-only one: default-provider models plus
those of the organization's enabled providers, minus models the organization hid. A hidden model is not listed in any picker and is refused for
new requests (like a model nobody was granted); grants and stored ids are kept, so unhiding restores it.
Authorization, defaults, provisioning and the pickers read it. An unreachable provider is
reported per provider and does not hide the others.

## Delivery

1. Backend: tables, encryption, outbound check, provider service, resolver, `llm_client`, catalog, admin API.
2. Admin UI (Models → Providers, per-model dialog), docs, changelog, real-model acceptance.
