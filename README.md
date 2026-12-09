<picture>
	<source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/Supscale/sculdoc-python/main/.github/assets/banner-light.png">
	<img alt="Sculdoc Python SDK: PDF documents, exact at every render" src="https://raw.githubusercontent.com/Supscale/sculdoc-python/main/.github/assets/banner-dark.png">
</picture>

# Sculdoc Python SDK

[![PyPI](https://img.shields.io/pypi/v/sculdoc-client)](https://pypi.org/project/sculdoc-client/)
[![Python](https://img.shields.io/pypi/pyversions/sculdoc-client)](https://pypi.org/project/sculdoc-client/)
![Typed](https://img.shields.io/badge/typing-typed-blue)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/Supscale/sculdoc-python/blob/main/LICENSE)
[![Docs](https://img.shields.io/badge/docs-sculdoc.com-7c3aed)](https://sculdoc.com/en/docs/integration)

The official Python client of the [Sculdoc](https://sculdoc.com) API: generate PDF documents from versioned
templates, one at a time or in batches, check data against the contract of a template version, send any PDF for
signature with Sculdoc Sign, and verify webhooks.

- **Streamed synchronous renders** and **asynchronous jobs** (batches as a ZIP archive or a merged PDF), polled with
  exponential backoff.
- **Typed errors**, one exception class per HTTP status, each carrying the stable machine `code` of the API.
- **Data contracts**: validate data against a pinned template version, read its JSON Schema.
- **Webhook verification**: HMAC-SHA256, constant-time comparison, replay window.
- **Sculdoc Sign**: send a render or any PDF for signature (anchors, verifications, presets), follow, remind, cancel,
  download the signed document and its evidence file, verify a signed PDF.
- Request and response models generated from the OpenAPI document of the API (pydantic v2), fully typed
  (`py.typed`).

## Why Sculdoc

- **Exact at every render.** The same template version and the same data give the same PDF, today and in ten years:
  the layout engine, the fonts and the assets are frozen with each version.
- **Versioned templates.** Every publication is an immutable version with its changelog. Your code pins the version it
  was tested with, and the data it sends is checked against the contract of that version (a JSON Schema).
- **Compliant documents.** PDF/A-2b for archiving, PDF/UA-1 for accessibility, Factur-X invoices, and an advanced
  electronic seal with a time stamp.
- **Sculdoc Sign.** Send any PDF for electronic signature, choose how each signer is verified, and keep the signed
  document with its evidence file.

Templates are designed in the Sculdoc editor (or written as code with the
[CLI](https://github.com/Supscale/sculdoc-cli)); this client renders them from your application.

## Contents

- [Why Sculdoc](#why-sculdoc)
- [Installation](#installation)
- [Quick start](#quick-start)
- [Authentication](#authentication)
- [Synchronous renders](#synchronous-renders)
- [Jobs and batches](#jobs-and-batches)
- [Retention](#retention)
- [Data contracts](#data-contracts)
- [Errors](#errors)
- [Retries and idempotency](#retries-and-idempotency)
- [Pagination](#pagination)
- [Webhooks](#webhooks)
- [Sculdoc Sign](#sculdoc-sign)
- [Reference](#reference)
- [Example](#example)
- [Versioning](#versioning)
- [Support](#support)
- [Security](#security)
- [License](#license)

## Installation

```bash
pip install sculdoc-client
# or: uv add sculdoc-client · poetry add sculdoc-client
```

It requires Python 3.10 or later, and depends on pydantic 2, urllib3 2, python-dateutil and typing-extensions.

## Quick start

```python
import os

from sculdoc_client import SculdocClient

with SculdocClient('https://sculdoc.com', os.environ['SCULDOC_API_KEY']) as sculdoc:
	with sculdoc.render('invoice', 3, {'number': 'INV-0042'}) as pdf:
		pdf.save('invoice.pdf')
		print(f'render {pdf.render_id}: {pdf.pages} page(s), sha256 {pdf.sha256}')
```

## Authentication

Every call is authenticated with an **API key of your organization**, sent in the `x-api-key` header. Create keys in
the Sculdoc dashboard (Settings → API keys) and keep them out of your source code.

| Access | Allows |
|---|---|
| `render` | Read published templates and their contracts, render documents, run jobs, download documents |
| `publish` | Everything `render` allows, plus creating templates, saving drafts, uploading assets and fonts, publishing versions and importing PDFs |

A key can also be limited to a folder of templates and to a list of IP ranges. `base_url` is the origin of the API,
without the `/v1` prefix (the client adds it).

```python
sculdoc = SculdocClient(
	'https://sculdoc.com',
	os.environ['SCULDOC_API_KEY'],
	on_warning=lambda w: logger.warning('%s: %s', w.code, w.message),  # the `warnings` module by default
	timeout=30.0,  # seconds, per request
)
```

Use the client as a context manager, or call `close()`, to release its connection pool.

## Synchronous renders

`render` returns the PDF as a stream, with what the API reported about it. Read it once, with `save()`, `read()` or
`iter_bytes()`, and use it as a context manager to release the connection when you do not read it to the end.

```python
with sculdoc.render(
	'certificate',
	1,
	data,
	profile='archive',
	locale='en-GB',
	idempotency_key=f'certificate-{data["number"]}',
) as pdf:
	for chunk in pdf.iter_bytes():
		upload.write(chunk)
```

| Attribute | Description |
|---|---|
| `render_id` | Id of the render and of the stored document: `get_document(render_id)` returns a signed URL later |
| `retention` | Retention applied to the document: `organization`, `legal`, `days`, `until_download` or `none` |
| `version` | Version that was rendered |
| `pages`, `sha256` | Page count and SHA-256 digest of the PDF |
| `warnings` | Warnings of the API (also passed to `on_warning`) |

`data` is a `dict`, an object exposing `to_dict()` (the types of a version generated by
`sculdoc sdk generate --lang python`) or a pydantic model. `render_request(RenderRequest(...) | dict)` sends a full
request.

**Pin the version in production.** A template version is immutable: a pinned caller always gets the same layout and
the same data contract. `'latest'` is accepted with the warning `version.latest` (category `SculdocWarning`), and
refused with `422 version.unpinned` when your organization requires pinned versions.

Output profiles: `standard` (default), `archive` (PDF/A) and `accessible` (PDF/UA). `seal='b-t'` (or `True`)
applies the advanced electronic seal of the organization (PAdES) when its plan includes it.

## Jobs and batches

Large documents and batches go through asynchronous jobs. `run_job` submits a job and waits for it to end; the
output of a batch is a ZIP archive (`'zip'`, the default), one merged PDF (`'merged'`) or separate documents only
(`'separate'`).

```python
job = sculdoc.run_job(
	{
		'template': 'certificate',
		'version': 1,
		'items': [
			{'data': first, 'filename': 'CE-0042.pdf'},
			{'data': second, 'filename': 'CE-0043.pdf'},
		],
		'output': 'zip',
	},
	idempotency_key='certificates-2026-11-18',
	timeout=300,
)
archive = sculdoc.job_output(job.id)  # url, expires_at, content_type, sha256, size, pages
```

- `submit_job(request)` returns at once; `wait_for_job(job_id, timeout=600, initial_delay=0.5, max_delay=15)` polls
  with exponential backoff and returns the succeeded job, or raises `JobFailedError` (`error.job.error` tells why) or
  `JobTimeoutError` (the job goes on).
- Rather than polling, pass a `callbackUrl` in the request, or subscribe to the `job.completed` webhook.
- `job_items(job_id, status=..., limit=..., cursor=...)` lists the documents of a batch, page by page.

## Retention

By default, a document is kept as long as the setting of your organization says. `retention` chooses otherwise for
one render, or one job (`'retention'` in the request):

| `retention` | The PDF |
|---|---|
| `30` (days) | Kept that many days, at most what your plan keeps (`422 retention.exceeds_plan`) |
| `'until_download'` | Deleted after its first download, 24 hours at the latest; a synchronous PDF response is that download |
| `'none'` | Handed back in the response, never stored: synchronous renders only (`422 retention.async_none` for jobs) |

```python
with sculdoc.render('payslip', 2, data, retention='none') as pdf:
	pdf.save('payslip.pdf')  # pdf.retention == 'none': Sculdoc does not keep it
```

A document not kept raises `GoneError` with the code `document.not_retained` and its `render`: on `get_document`, on
the replay of the idempotency key of a render `none`, and after the single download of an `until_download` document.
Sculdoc always keeps the journal of the render, its manifest and the SHA-256 of the PDF. A
template under legal hold refuses any retention (`422 retention.legal_hold`), and an organization may disallow a
mode (`422 retention.mode_not_allowed`).

## Data contracts

Every published version has a data contract: a JSON Schema 2020-12 derived from the template. Data is validated
against it on every render; `validate` runs the same check without rendering.

```python
report = sculdoc.validate('certificate', 1, data)
if not report.valid:
	for issue in report.issues:
		print(f'{issue.path}: {issue.message}')

schema = sculdoc.schema('certificate', 1)  # JSON Schema of the data
```

For typed data and functions pinned to a version, generate an SDK with the Sculdoc CLI:
`sculdoc sdk generate --template certificate@1 --lang python --out sdk/`.

## Errors

Every non-2xx answer raises a subclass of `SculdocApiError`. It carries the HTTP `status`, the stable machine `code`
(for example `data.invalid` or `quota.key_renders_per_minute`), an English `message` meant for logs, the validation
`issues` (each with a JSON `path`) and the `request_id` to quote to support.

| Exception | Status | Typical codes |
|---|---|---|
| `BadRequestError` | 400 | `bad_request` (malformed body or parameters) |
| `AuthenticationError` | 401 | `unauthorized` (missing or revoked key) |
| `PermissionDeniedError` | 403 | `forbidden` (key access or folder scope), `api_key.ip_not_allowed`, `plan.feature_required` |
| `NotFoundError` | 404 | `not_found` (template, version, render or job unknown in the organization) |
| `ConflictError` | 409 | `idempotency.mismatch` (key reused with another request) |
| `GoneError` | 410 | `version.archived`, `document.expired` (deleted by the retention policy), `document.not_retained` (`render` gives the render and its manifest) |
| `ValidationError` | 422 | `data.invalid` (data refused by the contract), `version.unpinned`, `render.limits` |
| `RateLimitError` | 429 | `quota.*`; `retry_after` gives the seconds to wait |
| `SculdocApiError` | other | `unavailable` (503: retry later) |

```python
from sculdoc_client import RateLimitError, SculdocApiError, ValidationError

try:
	sculdoc.render('certificate', 1, data).close()
except ValidationError as e:
	for issue in e.issues:
		print(f'{issue.path}: {issue.message}')
except RateLimitError as e:
	print(f'rate limited: retry in {e.retry_after or 60} s')
except SculdocApiError as e:
	print(f'{e.status} {e.code} (request {e.request_id})')
```

`JobFailedError`, `JobTimeoutError` and `WebhookSignatureError` derive from `SculdocError`, the base class of every
error raised by the client. The complete catalogue of codes is in the [API reference](https://sculdoc.com/en/docs/api).

## Retries and idempotency

The client never retries on its own. Retry on `RateLimitError` (after `retry_after` seconds) and on `503
unavailable`; do not retry other 4xx errors. Send an `idempotency_key` with renders and jobs: a replay within 24
hours returns the first result instead of rendering again, and the same key with a different request is a
`ConflictError`.

```python
import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar('T')


def with_retry(call: Callable[[], T], attempts: int = 3) -> T:
	for n in range(1, attempts + 1):
		try:
			return call()
		except SculdocApiError as e:
			retryable = isinstance(e, RateLimitError) or e.status == 503
			if not retryable or n == attempts:
				raise
			delay = e.retry_after if isinstance(e, RateLimitError) and e.retry_after else 2**n
			time.sleep(delay)
	raise AssertionError('unreachable')


job = with_retry(lambda: sculdoc.submit_job(request, idempotency_key='INV-0042'))
```

## Pagination

Lists that can grow return one page and a `next_cursor`, `None` on the last page:

```python
cursor = None
while True:
	page = sculdoc.job_items(job.id, status='failed', limit=100, cursor=cursor)
	for item in page.items:
		print(item.index, item.error)
	if page.next_cursor is None:
		break
	cursor = page.next_cursor
```

## Webhooks

Webhook deliveries and job callbacks are signed with HMAC-SHA256 over `<timestamp>.<raw body>`, in the
`X-Sculdoc-Signature` header (`t=<unix seconds>,v1=<hex>`). Verify the **raw** body, before parsing it. With Flask:

```python
from flask import Flask, request
from sculdoc_client import SIGNATURE_HEADER, WebhookSignatureError, verify_webhook

app = Flask(__name__)


@app.post('/webhooks/sculdoc')
def sculdoc_webhook():
	try:
		event = verify_webhook(
			os.environ['SCULDOC_WEBHOOK_SECRET'], request.headers.get(SIGNATURE_HEADER), request.get_data()
		)
	except WebhookSignatureError:
		return '', 400
	if not already_processed(event.id):  # deliveries may be retried: dedupe on the id
		handle(event)
	return '', 200
```

The secret is the `whsec_…` secret of the subscription, or the callback secret of the organization for the
`callbackUrl` of a job. Timestamps more than 300 seconds away are refused (`tolerance`). Event types:
`job.completed`, `job.failed`, `job.lost`, `version.published`, `version.deprecated`, `import.completed`,
`import.failed`, `library.version.published`, `conformance.failed`; Sculdoc Sign: `envelope.sent`, `envelope.viewed`,
`recipient.signed`, `recipient.declined`, `envelope.completed`, `envelope.expired`, `envelope.canceled`
(`is_sign_event(event)` tells them apart, `SignWebhookData.from_event(event)` reads their `data`: `envelope_id`,
`title`, `status`, and the recipient, the reason or the digests); seal mandates: `seal_mandate.activated`,
`seal_mandate.canceled`, `seal_mandate.revoked`, `seal_mandate.expired`.

```python
from sculdoc_client import SignWebhookData, is_sign_event

if is_sign_event(event) and event.type == 'envelope.completed':
	signed = SignWebhookData.from_event(event)
	archive(signed.envelope_id, sculdoc.sign.document(signed.envelope_id))  # sha256: signed.final_sha256
```

## Sculdoc Sign

Sculdoc Sign sends a PDF to recipients who sign it through the link e-mailed to them; the last signature seals the
final document with its evidence file. The calls need an API key with `sign` access (it sees the envelopes only):
render with a `render` key, then send with a `sign` key. `sculdoc.sign` groups them.

```python
from pathlib import Path

signer = SculdocClient('https://sculdoc.com', os.environ['SCULDOC_SIGN_KEY'])

# generate, then have it signed: the stored PDF of a render, sent as it is
envelope = signer.sign.from_render(
	pdf.render_id,
	title='Contract INV-0042',
	document_type='service-agreement',
	recipients=[
		{
			'key': 'client',
			'name': 'Ada Lovelace',
			'email': 'ada@example.com',
			'preset': 'reinforced',
			'phone': '+33612345678',
		}
	],
	send=True,
)

# any PDF (bytes or a path), uploaded as multipart: the anchors {{sign:client}} of its text place the fields of the
# recipient `client`
draft = signer.sign.create(
	Path('agreement.pdf'),
	title='Service agreement',
	recipients=[
		{
			'key': 'client',
			'name': 'Ada Lovelace',
			'email': 'ada@example.com',
			'verifications': ['email_link', 'email_code'],
		}
	],
	keep_documents=False,  # keep the evidence only, once the envelope is closed
)
signer.sign.send(draft.id)
```

- **Options**: keyword arguments, only those given are sent (the API applies its defaults): `message`,
  `signing_order`, `locale`, `expires_in_days`, `reminder_days`, `fields`, `anchors`, `signature_page`,
  `document_type`, `document_country`, `level_acknowledged`, `keep_documents`, `send`. Recipients and fields are
  mappings or the generated models `SignRecipientInput` and `SignFieldInput`.
- **Recipients**: `name`, `email`, `role` (`signer`, `approver`, `cc`), `routingOrder` (with
  `signing_order='sequential'`), and what Sculdoc checks before their signature: `verifications` (`email_link`,
  `email_code`, `sms_code`) or a `preset` (`simple`, `reinforced`: link and code by SMS to `phone`). The level is
  deduced from them; `sign.guide()` gives the recommended and minimum level of each `document_type` (an envelope under
  the minimum is refused unless `level_acknowledged=True`).
- **Fields**: anchors in the text of the PDF (`{{sign:<key>}}`, `{{sign:<key>:initials}}`, `:date`, `:name`, with an
  optional size `:60x20` in mm), signature fields already in the PDF or coordinates (`fields`), or `sign.set_fields`
  on a draft; a page of signatures is added for the signers no field places (`signature_page`).
- **Follow-up**: `sign.get` (journal and check of its chain), `sign.list`, `sign.overview`, `sign.remind`,
  `sign.reassign` (correct an address), `sign.unblock_otp`, `sign.signing_url` (a one-hour link for a recipient your
  application identified), `sign.cancel`, `sign.duplicate`, `sign.delete` (a draft).
- **Documents** (bytes): `sign.document(envelope_id, 'final' | 'prepared' | 'original')`, `sign.proof(envelope_id)`
  (the evidence file), `sign.page(envelope_id, page)` (PNG of a page), `sign.appearance(envelope_id, recipient_id)`.
- **Verification**: `sign.verify(pdf)` checks every signature of a PDF and finds its envelope; `sign.verify_digest`
  asks whether an envelope recorded a document of this SHA-256. Public: any key, or none, may call it.

Errors of Sign are the typed errors above with a `sign.*` code, e.g. `ConflictError` `sign.not_draft` when sending an
envelope already sent, `ValidationError` `sign.level_below_minimum`.

## Reference

| Method | Description |
|---|---|
| `render(template, version, data=None, *, sample, profile, locale, seal, retention, idempotency_key)` | Synchronous render, PDF streamed (`RenderedPdf`) |
| `render_request(request, *, idempotency_key)` | Synchronous render of a full `RenderRequest` |
| `get_render(render_id)` | Details of a render |
| `get_document(document_id)` | Signed URL of a stored PDF (a render, or an item of a batch) |
| `submit_job(request, *, idempotency_key)` | Submit an asynchronous job (one document or a batch) |
| `get_job(job_id)` | Status of a job |
| `wait_for_job(job_id, *, timeout, initial_delay, max_delay)` | Poll until the job ends |
| `run_job(request, *, idempotency_key, timeout, initial_delay, max_delay)` | `submit_job`, then `wait_for_job` |
| `job_items(job_id, *, status, limit, cursor)` | Documents of a batch, paginated |
| `job_output(job_id)` | Signed URL of the ZIP archive or merged PDF of a batch |
| `validate(template, version, data)` | Check data against the contract of a version, without rendering |
| `templates(folder_id=None)` | Templates of the organization, or of one folder |
| `versions(template)` | Versions of a template |
| `version(template, ref)` | One version (a number or `'latest'`) |
| `schema(template, ref)` | JSON Schema of the data of a version |
| `sign.create`, `from_render`, `get`, `list`, `send`, `set_fields`, `page`, `remind`, `reassign`, `unblock_otp`, `duplicate`, `overview`, `signing_url`, `cancel`, `delete`, `document`, `proof`, `appearance`, `guide`, `verify`, `verify_digest` | Sculdoc Sign |
| `verify_webhook(secret, signature_header, body, *, tolerance)` | Verify a webhook delivery and return its event |

The request and response models (`RenderRequest`, `JobRequest`, `Job`, `Validation`, `SignEnvelope`…) are exported by
`sculdoc_client`; every model of the API is in `sculdoc_client.models`.

## Example

`examples/render_certificate.py`, shipped in the source distribution, validates data, renders a pinned version,
runs a batch and handles a typed error. `examples/send_for_signature.py` sends a render for signature by its id,
uploads a PDF whose anchors place the fields, sends it, hands a signing URL to a recipient, verifies a PDF and
cancels. They run against any Sculdoc API:

```bash
SCULDOC_API_KEY=sk_… SCULDOC_TEMPLATE=certificate SCULDOC_VERSION=1 SCULDOC_DATA=data.json \
	python examples/render_certificate.py
SCULDOC_API_KEY=sk_… SCULDOC_SIGN_KEY=sk_… SCULDOC_TEMPLATE=certificate SCULDOC_VERSION=1 SCULDOC_DATA=data.json \
	SCULDOC_SIGN_PDF=agreement.pdf python examples/send_for_signature.py
```

## Versioning

The official clients (TypeScript, Python, Java, .NET, PHP and Go) share one version number and are released together,
following [Semantic Versioning](https://semver.org): a minor version adds operations of the API, and only a major
version removes or changes one. They call version 1 of the API (`/v1`), whose changes are only additions: a client
keeps working when the API evolves. Each release is described in
[CHANGELOG.md](https://github.com/Supscale/sculdoc-python/blob/main/CHANGELOG.md).

## Support

- [Integration guide](https://sculdoc.com/en/docs/integration) · [Webhooks](https://sculdoc.com/en/docs/webhooks)
- [Sculdoc Sign](https://sculdoc.com/en/docs/sign) · [Levels of signature](https://sculdoc.com/en/docs/sign-levels)
- [API reference](https://sculdoc.com/en/docs/api)
- Questions and bug reports: [issues of this repository](https://github.com/Supscale/sculdoc-python/issues), or
  [contact@supscale.com](mailto:contact@supscale.com).

## Security

Please do not report a vulnerability in a public issue: follow
[SECURITY.md](https://github.com/Supscale/sculdoc-python/blob/main/SECURITY.md).

## License

[Apache-2.0](https://github.com/Supscale/sculdoc-python/blob/main/LICENSE). Copyright 2026 Supscale.
