"""Typed errors of the Sculdoc API.

One class per HTTP status a caller handles differently, all carrying the stable machine code of the API, the JSON
paths of validation issues and the request id to quote to support.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ._generated.models.render import Render

if TYPE_CHECKING:
	from ._generated.models.job import Job


@dataclass(frozen=True)
class Issue:
	"""A validation issue.

	Attributes:
		path: JSON path of the value at fault, e.g. `$.customer.name`.
		message: English description of the issue.
	"""

	path: str
	message: str


class SculdocError(Exception):
	"""Base class of every error raised by the client."""


class SculdocApiError(SculdocError):
	"""Any non-2xx answer of the API; the subclasses below type the statuses a caller handles differently.

	Attributes:
		status: HTTP status.
		code: Stable machine code, e.g. `data.invalid` (catalogue in the API reference).
		message: English message, meant for logs.
		issues: Validation issues, each with its JSON path.
		request_id: Id of the request, to quote to support.
	"""

	def __init__(
		self,
		status: int,
		code: str,
		message: str,
		issues: list[Issue] | None = None,
		request_id: str | None = None,
	) -> None:
		super().__init__(message)
		self.status = status
		self.code = code
		self.message = message
		self.issues = issues or []
		self.request_id = request_id

	def __str__(self) -> str:
		details = ''.join(f'\n  {i.path}: {i.message}' for i in self.issues)
		return f'{self.code} ({self.status}): {self.message}{details}'


class BadRequestError(SculdocApiError):
	"""400: malformed request (JSON, parameters)."""


class AuthenticationError(SculdocApiError):
	"""401: missing or revoked API key."""


class PermissionDeniedError(SculdocApiError):
	"""403: the API key may not do this (render key publishing, folder scope)."""


class NotFoundError(SculdocApiError):
	"""404: template, version, render, job… not found in the organization of the key."""


class ConflictError(SculdocApiError):
	"""409: conflict with the current state (idempotency key reused with another body, concurrent publication…)."""


class GoneError(SculdocApiError):
	"""410: archived version, document deleted by the retention (`document.expired`), or not kept as its caller asked
	(`document.not_retained`).

	Attributes:
		render: `document.not_retained`: the render, with its manifest and the SHA-256 of the PDF; `None` otherwise.
	"""

	def __init__(
		self,
		status: int,
		code: str,
		message: str,
		issues: list[Issue] | None = None,
		request_id: str | None = None,
		render: Render | None = None,
	) -> None:
		super().__init__(status, code, message, issues, request_id)
		self.render = render


class ValidationError(SculdocApiError):
	"""422: data refused by the contract of the version, publication refused, unpinned version refused (`issues`)."""


class RateLimitError(SculdocApiError):
	"""429: rate limit of the key or quota of the organization.

	Attributes:
		retry_after: Seconds before the same request may succeed, when the API tells.
	"""

	def __init__(
		self,
		status: int,
		code: str,
		message: str,
		issues: list[Issue] | None = None,
		request_id: str | None = None,
		retry_after: int | None = None,
	) -> None:
		super().__init__(status, code, message, issues, request_id)
		self.retry_after = retry_after


class JobFailedError(SculdocError):
	"""A job that ended in `failed`.

	Attributes:
		job: The failed job; `job.error` tells why.
	"""

	def __init__(self, job: Job) -> None:
		reason = f': {job.error.code}: {job.error.message}' if job.error else ''
		super().__init__(f'job {job.id} failed{reason}')
		self.job = job


class JobTimeoutError(SculdocError):
	"""`wait_for_job` gave up before the job ended; the job goes on (wait again, or use a webhook).

	Attributes:
		job: The job as last seen.
	"""

	def __init__(self, job: Job) -> None:
		super().__init__(f'job {job.id} still {job.status} after the wait timeout')
		self.job = job


class WebhookSignatureError(SculdocError):
	"""A webhook delivery whose signature or timestamp does not check out."""


_BY_STATUS: dict[int, type[SculdocApiError]] = {
	400: BadRequestError,
	401: AuthenticationError,
	403: PermissionDeniedError,
	404: NotFoundError,
	409: ConflictError,
	410: GoneError,
	422: ValidationError,
}


def _header(headers: Mapping[str, str] | None, name: str) -> str | None:
	if not headers:
		return None
	for key, value in headers.items():
		if key.lower() == name:
			return value
	return None


def _render(parsed: Any) -> Render | None:
	"""The render beside the error of `document.not_retained`, if it reads as one."""
	raw = parsed.get('render') if isinstance(parsed, dict) else None
	if not isinstance(raw, dict):
		return None
	try:
		return Render.from_dict(raw)
	except ValueError:
		return None


def error_from_response(status: int, body: bytes | str | None, headers: Mapping[str, str] | None) -> SculdocApiError:
	"""Builds the typed error of a non-2xx answer of the API.

	Args:
		status: HTTP status of the answer.
		body: Its body, `{ "error": { "code", "message", "issues", "retryAfter" }, "requestId" }`.
		headers: Its headers (`Retry-After` of a 429).
	"""
	parsed: Any = None
	if body:
		try:
			parsed = json.loads(body)
		except ValueError:
			parsed = None
	error = parsed.get('error') if isinstance(parsed, dict) else None
	if isinstance(error, dict) and isinstance(error.get('code'), str) and isinstance(error.get('message'), str):
		code: str = error['code']
		message: str = error['message']
		raw_issues = error.get('issues')
		issues = [
			Issue(str(i.get('path', '$')), str(i.get('message', '')))
			for i in (raw_issues if isinstance(raw_issues, list) else [])
			if isinstance(i, dict)
		]
		request_id = parsed.get('requestId') if isinstance(parsed.get('requestId'), str) else None
		retry_after = error.get('retryAfter') if isinstance(error.get('retryAfter'), int) else None
	else:
		code, message, issues, request_id, retry_after = f'http.{status}', f'HTTP {status}', [], None, None
	if status == 410:
		return GoneError(status, code, message, issues, request_id, _render(parsed))
	if status == 429:
		if retry_after is None:
			header = _header(headers, 'retry-after')
			retry_after = int(header) if header and header.isdigit() and int(header) > 0 else None
		return RateLimitError(status, code, message, issues, request_id, retry_after)
	return _BY_STATUS.get(status, SculdocApiError)(status, code, message, issues, request_id)
