# LiteLLM integration

## Purpose

MHAB-GPT uses Open WebUI's OpenAI-compatible connection support to reach the
LiteLLM proxy. `litellm.example.org` below is a placeholder for your gateway's
host name. LiteLLM supplies the available
model list and handles chat-completion requests.

Official references:

- <https://docs.openwebui.com/getting-started/quick-start/connect-a-provider/starting-with-openai-compatible/>
- <https://docs.litellm.ai/docs/>

## Connection settings

Open MHAB-GPT and go to **Settings > Admin > Connections**. Under
**Manage OpenAI API Connections**, add or edit the connection with these values:

| Field | Value | Notes |
| --- | --- | --- |
| Connection Type | `External` | The LiteLLM proxy is outside this local instance. |
| URL | `https://litellm.example.org/v1` | This is the API base URL, not a complete operation URL. |
| Auth | `Bearer` | Paste only the raw LiteLLM API key; do not include the word `Bearer`. |
| API Type | `Chat Completions` | Uses LiteLLM's `/v1/chat/completions` endpoint. |
| Enabled | On | The connection must be enabled for its models to appear. |
| Forward cookies | Off | Never send MHAB-GPT browser/session cookies to an external provider. |
| Headers | Empty | Add JSON headers only if the LiteLLM administrator explicitly requires them. |
| Passthrough params | Empty | Add parameters only for a known model-specific requirement. |
| Prefix ID | Empty | Set only when model IDs must be disambiguated from another connection. |
| Provider | `LiteLLM` when available | `Default` also works for normal chat; `LiteLLM` enables provider-specific behavior. |
| Model IDs | Empty initially | An empty allowlist imports every model returned by `/v1/models`. |
| Tags | Optional | Organizational only. |

Do not append `/models`, `/chat/completions`, or another `/v1` to the URL. Open
WebUI constructs these operation paths from the base URL.

## Current deployment status

A working deployment has one enabled OpenAI-compatible connection with the
gateway's base URL, Bearer authentication and the Chat Completions API type,
and a LiteLLM key limited to the model alias set as `MHAB_BASE_MODEL_ID`. The
key is stored only in Open WebUI's data (or the deployment's private `.env`)
and is never recorded in this repository.

## Authentication

The API-key field must contain the key value by itself. With **Bearer** selected,
Open WebUI sends:

```http
Authorization: Bearer <api-key>
```

Do not put an API key in this repository, screenshots, documentation, shell
history, or source-controlled configuration. Open WebUI persists the connection
configuration in `backend/shared/data/`, so backups of that directory must be
treated as sensitive.

## Model discovery

Open WebUI requests:

```text
GET https://litellm.example.org/v1/models
```

Leave **Model IDs** empty to make every model returned by that endpoint
available. To restrict the UI, add only the exact LiteLLM model aliases that
should be selectable.

If verification succeeds but no models appear, obtain the permitted model
aliases from the LiteLLM administrator and add them manually under **Model
IDs**.

## Verify the connection

1. Click the refresh/verification icon beside the URL.
2. Confirm Open WebUI reports that the server connection is verified.
3. Save the connection.
4. Open a new chat and check that the expected model aliases appear.
5. Send a short test message and confirm a streamed response completes.

An unauthenticated request to the configured `/v1/models` route currently
returns HTTP `401` with a LiteLLM-style missing-key error. This confirms the
host and route exist, but only a successful check using an authorized key proves
that the key and its model permissions are valid.

For an administrator-controlled terminal check, place the key in the current
process's `LITELLM_API_KEY` environment variable without writing it to disk,
then run:

```powershell
$headers = @{ Authorization = "Bearer $env:LITELLM_API_KEY" }
Invoke-RestMethod `
    -Uri "https://litellm.example.org/v1/models" `
    -Headers $headers
```

Remove the temporary variable afterward:

```powershell
Remove-Item Env:LITELLM_API_KEY
```

## API-type choice

Use **Chat Completions** unless the LiteLLM administrator has explicitly
enabled and validated a Responses-compatible endpoint for the required models.
Changing the connection to **Responses** changes the request schema and can
break models or proxy routes that only implement `/v1/chat/completions`.

## Troubleshooting

### Verification returns 401

The key is absent, invalid, expired, or not authorized. Confirm that **Bearer**
is selected and that the key field contains only the raw key.

### Verification returns 404

Confirm the URL is exactly `https://litellm.example.org/v1`. A common mistake is
entering a full endpoint or duplicating the version path, such as `/v1/v1`.

### Verification reports a network problem

Check the launcher console for the underlying error. A transient Windows DNS
lookup failure may appear as `getaddrinfo failed`; retry after confirming
`Resolve-DnsName litellm.example.org` returns an address. A transient lookup failure usually succeeds on retry.

### Models do not appear

- Refresh the connection after saving.
- Confirm the key can call `/v1/models`.
- Add exact LiteLLM model aliases manually under **Model IDs**.
- Check whether a non-empty Model IDs list is unintentionally filtering models.

### A model appears but chat fails

- Confirm **API Type** is **Chat Completions**.
- Verify the selected model alias is permitted for the API key.
- Inspect the MHAB-GPT launcher console for the upstream HTTP status and error.
- Ask the LiteLLM administrator whether the alias maps to a healthy provider.

### Tools or reasoning parameters fail

LiteLLM and the target model must both support the requested feature. Keep
passthrough parameters empty by default. Add a parameter only when its spelling
and schema have been confirmed for the LiteLLM deployment and target model.
