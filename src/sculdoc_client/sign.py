"""Sculdoc Sign: PDF documents sent for signature, through the API of the organization (`SculdocClient.sign`).

Any PDF (uploaded as multipart) or the stored PDF of a render is sent to recipients who sign it through the link
e-mailed to them; the last signature seals the final document with its evidence file (webhook events `envelope.*`
and `recipient.*`). The calls need an API key with `sign` access; the public verification needs none.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TypeVar
from urllib.parse import quote

from pydantic import BaseModel
from urllib3 import encode_multipart_formdata

from ._generated.api.sign_api import SignApi
from ._generated.api.sign_public_documents_api import SignPublicDocumentsApi
from ._generated.api.sign_recipients_api import SignRecipientsApi
from ._generated.models.list_sign_envelopes200_response import ListSignEnvelopes200Response
from ._generated.models.reassign_sign_recipient_request import ReassignSignRecipientRequest
from ._generated.models.remind_sign_envelope200_response import RemindSignEnvelope200Response
from ._generated.models.remind_sign_envelope_request import RemindSignEnvelopeRequest
from ._generated.models.sign_envelope import SignEnvelope
from ._generated.models.sign_envelope_create import SignEnvelopeCreate
from ._generated.models.sign_envelope_detail import SignEnvelopeDetail
from ._generated.models.sign_envelope_placed import SignEnvelopePlaced
from ._generated.models.sign_envelope_status import SignEnvelopeStatus
from ._generated.models.sign_envelope_update import SignEnvelopeUpdate
from ._generated.models.sign_field_input import SignFieldInput
from ._generated.models.sign_fields_update import SignFieldsUpdate
from ._generated.models.sign_fields_update_fields_inner import SignFieldsUpdateFieldsInner
from ._generated.models.sign_guide import SignGuide
from ._generated.models.sign_overview import SignOverview
from ._generated.models.sign_recipient_input import SignRecipientInput
from ._generated.models.sign_recipient_url import SignRecipientUrl
from ._generated.models.sign_verification import SignVerification
from ._generated.models.sign_verify_record import SignVerifyRecord
from .errors import SculdocError

if TYPE_CHECKING:
	from .client import SculdocClient

PdfSource = bytes | bytearray | memoryview | str | os.PathLike[str]
"""A PDF: its bytes, or the path of the file (`str` or `Path`)."""
SignDocumentVersion = Literal['final', 'current', 'prepared', 'original']
"""A PDF of an envelope: `final` (sealed, evidence file attached, once completed), `current` (as it stands, with the
signatures applied so far), `prepared` (the document the recipients sign: page of signatures added, anchors masked) or
`original` (as uploaded or rendered)."""
M = TypeVar('M', bound=BaseModel)


def _wire(value: Any) -> Any:
	"""A request value as JSON: the fields of generated models that were set (the API applies its defaults to the
	others, the generated `to_dict()` would send the defaults of the OpenAPI document), mappings, lists, enums."""
	if isinstance(value, BaseModel):
		fields = type(value).model_fields
		if 'actual_instance' in fields:  # an anyOf or oneOf wrapper of the generator
			return _wire(value.actual_instance)  # type: ignore[attr-defined]  # declared by the wrapper
		return {
			(info.alias or name): _wire(getattr(value, name))
			for name, info in fields.items()
			if name in value.model_fields_set and getattr(value, name) is not None
		}
	if isinstance(value, Enum):
		return value.value
	if isinstance(value, Mapping):
		return {str(k): _wire(v) for k, v in value.items()}
	if isinstance(value, (list, tuple)):
		return [_wire(v) for v in value]
	if isinstance(value, (datetime, date)):
		return value.isoformat()
	return value


def _pdf(pdf: PdfSource, file_name: str | None) -> tuple[str, bytes]:
	"""File name and bytes of a PDF given as bytes or as a path."""
	if isinstance(pdf, (bytes, bytearray, memoryview)):
		return file_name or 'document.pdf', bytes(pdf)
	path = Path(pdf)
	return file_name or path.name, path.read_bytes()


def _segment(value: str | int) -> str:
	return quote(str(value), safe='')


def _model(parse: Callable[[str], M | None], data: bytes) -> M:
	"""A response body read by the `from_json` of a generated model."""
	model = parse(data.decode('utf-8')) if data else None
	if model is None:
		raise SculdocError('empty response of the API')
	return model


def _envelope(
	*,
	title: str,
	recipients: Sequence[SignRecipientInput | Mapping[str, Any]],
	message: str | None,
	signing_order: Literal['parallel', 'sequential'] | None,
	locale: Literal['fr', 'en'] | None,
	expires_in_days: int | None,
	reminder_days: Sequence[int] | None,
	fields: Sequence[SignFieldInput | Mapping[str, Any]] | None,
	anchors: Mapping[str, Any] | None,
	signature_page: Literal['auto', 'always', 'never'] | None,
	document_type: str | None,
	document_country: str | None,
	level_acknowledged: bool | None,
	keep_documents: bool | None,
	send: bool | None,
) -> dict[str, Any]:
	"""JSON of the options of an envelope: only those given, the API applies its defaults to the others."""
	body: dict[str, Any] = {'title': title, 'recipients': _wire(list(recipients))}
	for key, value in (
		('message', message),
		('signingOrder', signing_order),
		('locale', locale),
		('expiresInDays', expires_in_days),
		('reminderDays', None if reminder_days is None else list(reminder_days)),
		('fields', None if fields is None else _wire(list(fields))),
		('anchors', anchors),
		('signaturePage', signature_page),
		('documentType', document_type),
		('documentCountry', document_country),
		('levelAcknowledged', level_acknowledged),
		('keepDocuments', keep_documents),
		('send', send),
	):
		if value is not None:
			body[key] = _wire(value)
	SignEnvelopeCreate.from_dict(body)  # checked like the generated operations check their arguments
	return body


class Sign:
	"""Sculdoc Sign, as `SculdocClient.sign`: envelopes (a PDF, its recipients and their fields), their follow-up,
	their documents, and the public verification of signed PDFs.

	Each method raises the typed errors of the client (`SculdocApiError` and its subclasses) with a `sign.*` code,
	e.g. `ConflictError` `sign.not_draft` when sending an envelope already sent, `ValidationError`
	`sign.level_below_minimum` for verifications under the minimum level of the `document_type`.
	"""

	def __init__(self, client: SculdocClient) -> None:
		self._client = client
		api_client = client._client
		self._api = SignApi(api_client)
		self._public = SignPublicDocumentsApi(api_client)
		self._verification = SignRecipientsApi(api_client)

	def create(
		self,
		pdf: PdfSource,
		file_name: str | None = None,
		*,
		title: str,
		recipients: Sequence[SignRecipientInput | Mapping[str, Any]],
		message: str | None = None,
		signing_order: Literal['parallel', 'sequential'] | None = None,
		locale: Literal['fr', 'en'] | None = None,
		expires_in_days: int | None = None,
		reminder_days: Sequence[int] | None = None,
		fields: Sequence[SignFieldInput | Mapping[str, Any]] | None = None,
		anchors: Mapping[str, Any] | None = None,
		signature_page: Literal['auto', 'always', 'never'] | None = None,
		document_type: str | None = None,
		document_country: str | None = None,
		level_acknowledged: bool | None = None,
		keep_documents: bool | None = None,
		send: bool | None = None,
	) -> SignEnvelopePlaced:
		"""Creates an envelope from a PDF (25 MB at most, uploaded as multipart); a draft unless `send=True`.

		The anchors of its text (`{{sign:client}}`, `{{sign:client:initials}}`, `:date`, `:name`) place the fields
		of each recipient by its `key`. The options left out are not sent: the API applies its defaults (parallel
		order, French, 30 days, reminders 2 and 5 days after the invitation, a page of signatures for the signers no
		field places, the documents kept).

		Args:
			pdf: The PDF: its bytes, or the path of the file.
			file_name: Name of the uploaded file (the name of the path, or `document.pdf`, by default).
			title: Title of the envelope, shown to the recipients.
			recipients: `SignRecipientInput` models or mappings (`key`, `name`, `email`, `phone`, `role`,
				`routingOrder`, `verifications` or `preset`, `phoneSource`): what Sculdoc checks before each signature,
				the level being deduced from it.
			message: Shown to the recipients as plain text.
			signing_order: `parallel` (every signer invited at once) or `sequential` (by increasing `routingOrder`).
			locale: Language of the e-mails, the signing page and the evidence file: `fr` or `en`.
			expires_in_days: Days the envelope stays open once sent (1 to 90).
			reminder_days: Days after the invitation when the recipients who have not signed are reminded (empty:
				none).
			fields: `SignFieldInput` models or mappings: a signature field of the PDF by its `name`, or coordinates
				(`page` from 0, `x`, `y` of the bottom left corner, `w`, `h`, `unit` `pt` or `mm`).
			anchors: `{'hide': False}` leaves the anchor texts visible to the signers (masked by default).
			signature_page: `auto`, `always` or `never`: the page of signatures added at the end of the document.
			document_type: Type of document of the guide of the levels (`guide()`), e.g. `service-agreement`.
			document_country: Country of the guide the type is read for (`EU` by default, `FR`, `ES`, `AD`, `DE`).
			level_acknowledged: Confirms verifications under the minimum level of `document_type`.
			keep_documents: `False` keeps the evidence only once the envelope is closed.
			send: Sends the envelope at once.

		Returns:
			The envelope with its fields and what was read of its document (page sizes, fields, anchors, warnings).
		"""
		body = _envelope(
			title=title,
			recipients=recipients,
			message=message,
			signing_order=signing_order,
			locale=locale,
			expires_in_days=expires_in_days,
			reminder_days=reminder_days,
			fields=fields,
			anchors=anchors,
			signature_page=signature_page,
			document_type=document_type,
			document_country=document_country,
			level_acknowledged=level_acknowledged,
			keep_documents=keep_documents,
			send=send,
		)
		name, content = _pdf(pdf, file_name)
		data, content_type = encode_multipart_formdata(
			[('envelope', json.dumps(body)), ('document', (name, content, 'application/pdf'))]
		)
		return _model(
			SignEnvelopePlaced.from_json,
			self._client._send('POST', '/sign/envelopes', body=data, content_type=content_type),
		)

	def from_render(
		self,
		render_id: str,
		*,
		title: str,
		recipients: Sequence[SignRecipientInput | Mapping[str, Any]],
		message: str | None = None,
		signing_order: Literal['parallel', 'sequential'] | None = None,
		locale: Literal['fr', 'en'] | None = None,
		expires_in_days: int | None = None,
		reminder_days: Sequence[int] | None = None,
		fields: Sequence[SignFieldInput | Mapping[str, Any]] | None = None,
		anchors: Mapping[str, Any] | None = None,
		signature_page: Literal['auto', 'always', 'never'] | None = None,
		document_type: str | None = None,
		document_country: str | None = None,
		level_acknowledged: bool | None = None,
		keep_documents: bool | None = None,
		send: bool | None = None,
	) -> SignEnvelopePlaced:
		"""Creates an envelope from the stored PDF of a render of the organization, sent for signature as it is.

		Args:
			render_id: Id of the render (`RenderedPdf.render_id`); its document must be stored.
			title: Title of the envelope. The other options are those of `create`.
		"""
		body = _envelope(
			title=title,
			recipients=recipients,
			message=message,
			signing_order=signing_order,
			locale=locale,
			expires_in_days=expires_in_days,
			reminder_days=reminder_days,
			fields=fields,
			anchors=anchors,
			signature_page=signature_page,
			document_type=document_type,
			document_country=document_country,
			level_acknowledged=level_acknowledged,
			keep_documents=keep_documents,
			send=send,
		)
		return _model(
			SignEnvelopePlaced.from_json,
			self._client._send_json('POST', '/sign/envelopes', {**body, 'renderId': render_id}),
		)

	def get(self, envelope_id: str) -> SignEnvelopeDetail:
		"""An envelope with its recipients, its fields, its chained journal (`events`) and the check of its `chain`."""
		return self._client._call(self._api.get_sign_envelope, envelope_id)

	def list(
		self,
		*,
		status: SignEnvelopeStatus
		| Literal['draft', 'sent', 'completed', 'declined', 'expired', 'canceled']
		| None = None,
		q: str | None = None,
		from_: str | date | None = None,
		to: str | date | None = None,
		limit: int | None = None,
		cursor: str | None = None,
	) -> ListSignEnvelopes200Response:
		"""One page of the envelopes of the organization, the latest first.

		Args:
			status: Only the envelopes in this state.
			q: Title, or name or e-mail of a recipient (contains, case-insensitive).
			from_: Created on or after this day (`YYYY-MM-DD` or a `date`, UTC).
			to: Created on or before this day.
			limit: Page size (200 at most).
			cursor: `next_cursor` of the previous page; `None` on the last page.
		"""
		return self._client._call(
			self._api.list_sign_envelopes,
			status=status,
			q=q,
			var_from=from_,
			to=to,
			limit=limit,
			cursor=cursor,
		)

	def send(self, envelope_id: str) -> SignEnvelope:
		"""Sends a draft: each recipient (or the first group of a sequential order) receives their link."""
		return self._client._call(self._api.send_sign_envelope, envelope_id)

	def update(self, envelope_id: str, update: SignEnvelopeUpdate | Mapping[str, Any]) -> SignEnvelopePlaced:
		"""Changes a draft before it is sent: its terms and, when given, the whole list of its recipients.

		Args:
			envelope_id: Id of the draft.
			update: The terms changed (`title`, `message`, `recipients`…); the others stay as they are. A recipient
				kept by its `id` keeps its fields; a missing one is removed with them.

		Raises:
			ConflictError: `sign.not_draft`, the envelope was already sent.
		"""
		body = _wire(update)
		SignEnvelopeUpdate.from_dict(body)  # checked like the generated operations check their arguments
		return _model(
			SignEnvelopePlaced.from_json,
			self._client._send_json('PATCH', f'/sign/envelopes/{_segment(envelope_id)}', body),
		)

	def set_fields(
		self,
		envelope_id: str,
		fields: Sequence[SignFieldsUpdateFieldsInner | Mapping[str, Any]],
		*,
		signature_page: Literal['auto', 'always', 'never'] | None = None,
	) -> SignEnvelopePlaced:
		"""Places the fields of a draft by hand; they replace all its fields.

		Args:
			envelope_id: Id of the draft.
			fields: Rectangles in points from the bottom left of the page (`recipientId`, `type`, `page`, `box`), or
				signature fields of the PDF by `name`.
			signature_page: `auto`, `always` or `never` (unchanged when left out).
		"""
		body: dict[str, Any] = {'fields': _wire(list(fields))}
		if signature_page is not None:
			body['signaturePage'] = signature_page
		SignFieldsUpdate.from_dict(body)  # checked like the generated operations check their arguments
		return _model(
			SignEnvelopePlaced.from_json,
			self._client._send_json('PUT', f'/sign/envelopes/{_segment(envelope_id)}/fields', body),
		)

	def page(self, envelope_id: str, page: int, width: Literal[600, 1000, 1600] = 1000) -> bytes:
		"""A page of the original document (from 0) as a PNG image, 600, 1000 or 1600 pixels wide."""
		return bytes(
			self._client._call(
				self._api.get_sign_envelope_page, envelope_id, str(page), width=width, _headers={'Accept': 'image/png'}
			)
		)

	def remind(self, envelope_id: str, recipient_ids: Sequence[str] | None = None) -> RemindSignEnvelope200Response:
		"""Reminds every recipient awaited, or those given (new links); besides, the API reminds them on the days of
		`reminder_days`.

		Returns:
			`reminded`: the number of recipients reminded.
		"""
		request = None if recipient_ids is None else RemindSignEnvelopeRequest(recipientIds=[*recipient_ids])
		return self._client._call(self._api.remind_sign_envelope, envelope_id, request)

	def reassign(self, envelope_id: str, recipient_id: str, email: str, name: str | None = None) -> SignEnvelope:
		"""Corrects the address (and the name) of a recipient who has not signed: a new link, the former one revoked."""
		request = (
			ReassignSignRecipientRequest(email=email)
			if name is None
			else ReassignSignRecipientRequest(email=email, name=name)
		)
		return self._client._call(self._api.reassign_sign_recipient, envelope_id, recipient_id, request)

	def unblock_otp(self, envelope_id: str, recipient_id: str) -> SignEnvelope:
		"""Unblocks a recipient blocked by wrong one-time codes (their number checked with them): the wrong codes
		before no longer count."""
		return self._client._call(self._api.unblock_sign_recipient_otp, envelope_id, recipient_id)

	def duplicate(self, envelope_id: str) -> SignEnvelope:
		"""A new draft with the document, the terms and the recipients of an envelope."""
		return self._client._call(self._api.duplicate_sign_envelope, envelope_id)

	def overview(self) -> SignOverview:
		"""The envelopes of the organization at a glance: drafts, awaiting signatures, closed this month."""
		return self._client._call(self._api.get_sign_overview)

	def signing_url(self, envelope_id: str, recipient_id: str) -> SignRecipientUrl:
		"""A signing URL (one hour) for a recipient your application identified itself.

		Open it in a new window or a web view (the page refuses to be framed); the evidence file says so
		(`sender-app`).

		Returns:
			`url` and `expires_at`.
		"""
		return self._client._call(self._api.create_sign_recipient_url, envelope_id, recipient_id)

	def cancel(self, envelope_id: str, reason: str | None = None) -> SignEnvelope:
		"""Cancels an envelope (draft or sent): the links stop working (event `envelope.canceled`)."""
		return _model(
			SignEnvelope.from_json,
			self._client._send_json('POST', f'/sign/envelopes/{_segment(envelope_id)}/cancel', {'reason': reason}),
		)

	def delete(self, envelope_id: str) -> None:
		"""Deletes a draft; a sent envelope is kept (cancel it)."""
		self._client._call(self._api.delete_sign_envelope, envelope_id)

	def document(self, envelope_id: str, version: SignDocumentVersion = 'final') -> bytes:
		"""A PDF of the envelope: `final` (sealed, evidence file attached) once completed, `prepared` (the document
		the recipients sign: page of signatures added, anchors masked), or the `original`."""
		return bytes(
			self._client._call(
				self._api.get_sign_envelope_document,
				envelope_id,
				version=version,
				_headers={'Accept': 'application/pdf'},
			)
		)

	def proof(self, envelope_id: str) -> bytes:
		"""The evidence file of the envelope (PDF): its journal, the verifications and the signatures."""
		return bytes(
			self._client._call(self._api.get_sign_envelope_proof, envelope_id, _headers={'Accept': 'application/pdf'})
		)

	def appearance(self, envelope_id: str, recipient_id: str) -> bytes:
		"""The image of the signature a recipient drew, typed or imported (PNG), once they signed."""
		return bytes(
			self._client._call(
				self._api.get_sign_recipient_appearance, envelope_id, recipient_id, _headers={'Accept': 'image/png'}
			)
		)

	def guide(self) -> SignGuide:
		"""The guide of the levels, which level for which document (public): each `documentType` with its recommended and
		minimum levels. An envelope under the minimum of its type is refused unless `level_acknowledged=True`."""
		return self._client._call(self._public.get_sign_guide)

	def verify(self, pdf: PdfSource, file_name: str | None = None) -> SignVerification:
		"""Public verification of a signed PDF (read in memory, never stored; anyone may call it).

		Args:
			pdf: The PDF: its bytes, or the path of the file.
			file_name: Name of the uploaded file (the name of the path, or `document.pdf`, by default).

		Returns:
			Each signature, the `verdict` (`valid`, `modified`, `invalid`, `unsigned`), the PAdES level and the
			`record` of Sculdoc Sign (the envelope whose document it is).
		"""
		name, content = _pdf(pdf, file_name)
		data, content_type = encode_multipart_formdata([('document', (name, content, 'application/pdf'))])
		return _model(
			SignVerification.from_json,
			self._client._send('POST', '/sign/public/verify', body=data, content_type=content_type),
		)

	def verify_digest(self, envelope_id: str, sha256: str) -> SignVerification:
		"""Whether an envelope recorded a document of this SHA-256 digest (`record`), without sending the PDF."""
		return self._client._call(
			self._verification.verify_signed_document, SignVerifyRecord(envelopeId=envelope_id, sha256=sha256)
		)
