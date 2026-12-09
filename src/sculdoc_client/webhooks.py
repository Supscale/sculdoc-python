"""Verification of webhook deliveries and job callbacks.

Each delivery is a POST of a JSON envelope signed with HMAC-SHA256 over `<timestamp>.<raw body>`, in the header
`X-Sculdoc-Signature: t=<unix seconds>,v1=<hex>`. Check the signature on the raw body, before any JSON parsing,
refuse old timestamps (replays) and dedupe on the event id: deliveries may be retried.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any

from .errors import WebhookSignatureError

SIGNATURE_HEADER = 'x-sculdoc-signature'
"""Name of the header carrying the signature of a delivery (lowercase)."""


@dataclass(frozen=True)
class WebhookEvent:
	"""A verified event.

	Attributes:
		id: Id of the event; dedupe on it, a delivery may be retried.
		type: `job.completed`, `job.failed`, `job.lost`, `version.published`, `version.deprecated`,
			`import.completed`, `import.failed`, `library.version.published`, `conformance.failed`; Sculdoc Sign
			(`SIGN_EVENT_TYPES`, `is_sign_event`): `envelope.sent`, `envelope.viewed`, `recipient.signed`,
			`recipient.declined`, `envelope.completed`, `envelope.expired`, `envelope.canceled`; seal mandates:
			`seal_mandate.activated`, `seal_mandate.canceled`, `seal_mandate.revoked`, `seal_mandate.expired`.
		created_at: When the event occurred (ISO 8601).
		organization_id: Organization the event belongs to.
		data: Payload of the event, depending on its type.
	"""

	id: str
	type: str
	created_at: str
	organization_id: str
	data: dict[str, Any]


SIGN_EVENT_TYPES = frozenset(
	{
		'envelope.sent',
		'envelope.viewed',
		'recipient.signed',
		'recipient.declined',
		'envelope.completed',
		'envelope.expired',
		'envelope.canceled',
	}
)
"""Types of the events of Sculdoc Sign, whose `data` reads as a `SignWebhookData`."""


def is_sign_event(event: WebhookEvent) -> bool:
	"""Whether an event is one of Sculdoc Sign (`envelope.*`, `recipient.*`): its `data` reads as a
	`SignWebhookData` (`SignWebhookData.from_event`)."""
	return event.type.startswith(('envelope.', 'recipient.'))


@dataclass(frozen=True)
class SignWebhookData:
	"""Payload of an event of Sculdoc Sign: the envelope, and the recipient (`recipient.*`, `envelope.viewed`), the
	reason (`recipient.declined`, `envelope.canceled`) or the digests (`envelope.completed`).

	Attributes:
		envelope_id: Id of the envelope.
		title: Title of the envelope.
		status: State of the envelope after the event: `sent`, `completed`, `declined`, `expired`, `canceled`.
		recipient_id: The recipient the event is about, if any.
		email: E-mail address of that recipient.
		reason: Reason of a refusal or of a cancellation, if one was given.
		final_sha256: SHA-256 of the final document (`envelope.completed`).
		proof_sha256: SHA-256 of the evidence file (`envelope.completed`).
	"""

	envelope_id: str
	title: str
	status: str
	recipient_id: str | None = None
	email: str | None = None
	reason: str | None = None
	final_sha256: str | None = None
	proof_sha256: str | None = None

	@classmethod
	def from_event(cls, event: WebhookEvent) -> SignWebhookData:
		"""Reads the payload of an event of Sculdoc Sign.

		Raises:
			ValueError: The event is not one of Sculdoc Sign (`is_sign_event`).
		"""
		if not is_sign_event(event):
			raise ValueError(f'{event.type} is not an event of Sculdoc Sign')
		data = event.data

		def text(key: str) -> str | None:
			value = data.get(key)
			return value if isinstance(value, str) else None

		return cls(
			envelope_id=text('envelopeId') or '',
			title=text('title') or '',
			status=text('status') or '',
			recipient_id=text('recipientId'),
			email=text('email'),
			reason=text('reason'),
			final_sha256=text('finalSha256'),
			proof_sha256=text('proofSha256'),
		)


def verify_webhook(
	secret: str,
	signature_header: str | None,
	body: bytes | str,
	*,
	tolerance: int = 300,
	now: int | None = None,
) -> WebhookEvent:
	"""Verifies a delivery and returns its event.

	Args:
		secret: The `whsec_…` secret of the subscription, or the callback secret of the organization for the
			`callbackUrl` of a job.
		signature_header: Value of the `X-Sculdoc-Signature` header (`SIGNATURE_HEADER`).
		body: The raw body, as received (before any JSON parsing).
		tolerance: Largest accepted gap between the timestamp of the signature and now, in seconds.
		now: Current time in unix seconds (tests).

	Returns:
		The event of the delivery.

	Raises:
		WebhookSignatureError: Malformed header, timestamp out of tolerance, signature mismatch or body that is not
			an event envelope.
	"""
	fields: dict[str, str] = {}
	for part in (signature_header or '').split(','):
		key, sep, value = part.partition('=')
		if sep:
			fields[key.strip()] = value.strip()
	t, v1 = fields.get('t', ''), fields.get('v1', '')
	if not t.isdigit() or not v1:
		raise WebhookSignatureError('malformed signature header')
	current = int(time.time()) if now is None else now
	if abs(current - int(t)) > tolerance:
		raise WebhookSignatureError('timestamp out of tolerance')
	raw = body if isinstance(body, bytes) else body.encode('utf-8')
	expected = hmac.new(secret.encode('utf-8'), t.encode('ascii') + b'.' + raw, hashlib.sha256).hexdigest()
	if not hmac.compare_digest(expected, v1.lower()):
		raise WebhookSignatureError('signature mismatch')
	try:
		envelope = json.loads(raw)
	except ValueError as e:
		raise WebhookSignatureError('the body is not JSON') from e
	if not isinstance(envelope, dict):
		raise WebhookSignatureError('the body is not an event envelope')
	data = envelope.get('data')
	return WebhookEvent(
		id=str(envelope.get('id', '')),
		type=str(envelope.get('type', '')),
		created_at=str(envelope.get('createdAt', '')),
		organization_id=str(envelope.get('organizationId', '')),
		data=data if isinstance(data, dict) else {},
	)
