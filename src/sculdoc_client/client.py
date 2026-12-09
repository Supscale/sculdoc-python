"""Client of the Sculdoc API.

A thin layer over the code generated from the OpenAPI document of the API (`_generated`, openapi-generator): API key
authentication, synchronous renders streamed as PDF, jobs polled with exponential backoff, data contracts of template
versions, Sculdoc Sign (`sign`), typed errors, and the warnings of the API (`version.latest`: pin a version number in
production).
"""

from __future__ import annotations

import json
import time
import warnings
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, TypeVar

import urllib3
from pydantic import BaseModel

from ._generated.api.jobs_api import JobsApi
from ._generated.api.previews_api import PreviewsApi
from ._generated.api.renders_api import RendersApi
from ._generated.api.templates_api import TemplatesApi
from ._generated.api.versions_api import VersionsApi
from ._generated.api_client import ApiClient
from ._generated.configuration import Configuration
from ._generated.exceptions import ApiException
from ._generated.models.document import Document
from ._generated.models.job import Job
from ._generated.models.job_accepted import JobAccepted
from ._generated.models.job_output import JobOutput
from ._generated.models.job_request import JobRequest
from ._generated.models.list_job_items200_response import ListJobItems200Response
from ._generated.models.render_detail import RenderDetail
from ._generated.models.render_request import RenderRequest
from ._generated.models.template import Template
from ._generated.models.validate_request import ValidateRequest
from ._generated.models.validation import Validation
from ._generated.models.version import Version
from ._generated.models.version_summary import VersionSummary
from ._generated.models.warning import Warning as ApiWarning
from .errors import JobFailedError, JobTimeoutError, SculdocError, error_from_response
from .sign import Sign

__version__ = '0.4.0'

VersionRef = int | Literal['latest']
"""A version number, or `'latest'` (accepted with the warning `version.latest`; pin a number in production)."""
SealLevel = Literal['b-t', 'b-lta']
"""Level of the advanced electronic seal (PAdES B-T or B-LTA)."""
Retention = Literal['none', 'until_download'] | int | Mapping[str, Any]
"""Retention asked for a document: `'none'` (never stored, synchronous renders only), `'until_download'` (deleted
after its first download, 24 hours at the latest), a number of days (bounded by the plan), or a mapping
`{'mode': ..., 'days': ...}`."""
T = TypeVar('T')


class SculdocWarning(UserWarning):
	"""Category of the warnings of the API, reported through the `warnings` module unless `on_warning` is given.

	Filter it like any warning category, e.g. `warnings.simplefilter('error', SculdocWarning)` in tests.
	"""


def _report(warning: ApiWarning) -> None:
	# The default report goes through the `warnings` module: an unpinned version is a defect of the calling code,
	# shown once per call site instead of flooding the logs of a production loop, and filterable by category.
	warnings.warn(f'sculdoc: {warning.code}: {warning.message}', SculdocWarning, stacklevel=4)


def _jsonable(value: Any) -> Any:
	"""Data of a document as JSON values: dicts, objects exposing `to_dict()` (quicktype), pydantic models."""
	if isinstance(value, BaseModel):
		return value.model_dump(by_alias=True, mode='json', exclude_none=True)
	to_dict = getattr(value, 'to_dict', None)
	if callable(to_dict):
		return to_dict()
	if isinstance(value, Mapping):
		return {str(k): _jsonable(v) for k, v in value.items()}
	if isinstance(value, (list, tuple)):
		return [_jsonable(v) for v in value]
	return value


def _request_body(request: RenderRequest | JobRequest | Mapping[str, Any]) -> dict[str, Any]:
	"""JSON body of a render or job request. A generated model built by `from_dict` emits `"data": null` for an absent
	`data`, which the API takes as given (exclusive with `sample` and `items`): absent stays absent."""
	body: dict[str, Any] = dict(request.to_dict() if isinstance(request, (RenderRequest, JobRequest)) else request)
	if isinstance(body.get('seal'), (bool, str)):
		body['seal'] = _seal(body['seal'])
	if isinstance(body.get('retention'), (int, str)):
		body['retention'] = _retention(body['retention'])
	items = body.get('items')
	if isinstance(items, list):
		body['items'] = [_without_null_data(_jsonable(item)) for item in items]
	if 'data' in body:
		body['data'] = _jsonable(body['data'])
	return _without_null_data(body)


def _without_null_data(value: Any) -> Any:
	if isinstance(value, dict) and 'data' in value and value['data'] is None:
		return {k: v for k, v in value.items() if k != 'data'}
	return value


def _warnings_of_header(header: str | None, resolved: str | None) -> list[ApiWarning]:
	codes = [c.strip() for c in (header or '').split(',') if c.strip()]
	return [
		ApiWarning(
			code=code,
			message=f'version "latest" resolved to {resolved or "?"}: pin a version number in production'
			if code == 'version.latest'
			else code,
		)
		for code in codes
	]


def _seal(seal: bool | SealLevel | Mapping[str, Any] | None) -> dict[str, Any] | None:
	if seal is None or seal is False:
		return None
	if seal is True:
		return {}
	if isinstance(seal, str):
		return {'level': seal}
	return dict(seal)


def _retention(retention: Retention | None) -> dict[str, Any] | None:
	if retention is None:
		return None
	if isinstance(retention, bool):
		raise TypeError('retention: a mode, a number of days or a mapping, not a boolean')
	if isinstance(retention, int):
		return {'mode': 'days', 'days': retention}
	if isinstance(retention, str):
		return {'mode': retention}
	return dict(retention)


class RenderedPdf:
	"""A synchronous render: the PDF as a stream, and what the API reported about it.

	The stream can be read once, with `iter_bytes()`, `read()` or `save()`. Use the object as a context manager to
	release the connection when the PDF is not read to the end.

	Attributes:
		render_id: Id of the render and of the stored document (`get_document(render_id)` returns a signed URL); with
			the retention `none` or `until_download`, the document is not stored (this response was its download).
		retention: Retention applied to the document (`organization`, `legal`, `days`, `until_download` or `none`),
			or `None` when the API did not report it.
		version: Version that was rendered (`latest` resolved to its number).
		pages: Page count of the PDF.
		sha256: SHA-256 digest of the PDF.
		warnings: Warnings of the API about this render.
	"""

	def __init__(
		self,
		response: urllib3.BaseHTTPResponse,
		*,
		render_id: str,
		version: int | None,
		pages: int | None,
		sha256: str | None,
		warnings: list[ApiWarning],
		retention: str | None = None,
	) -> None:
		self._response = response
		self._consumed = False
		self.render_id = render_id
		self.retention = retention
		self.version = version
		self.pages = pages
		self.sha256 = sha256
		self.warnings = warnings

	def iter_bytes(self, chunk_size: int = 65536) -> Iterator[bytes]:
		"""Yields the PDF in chunks, as it arrives; the connection is released at the end.

		Raises:
			SculdocError: The stream was already read.
		"""
		if self._consumed:
			raise SculdocError('the PDF stream was already read')
		self._consumed = True
		try:
			yield from self._response.stream(chunk_size)
		finally:
			self.close()

	def read(self) -> bytes:
		"""Reads the whole PDF into memory."""
		return b''.join(self.iter_bytes())

	def save(self, path: str | Path) -> Path:
		"""Writes the PDF to `path`, streaming it, and returns the path."""
		target = Path(path)
		with target.open('wb') as f:
			for chunk in self.iter_bytes():
				f.write(chunk)
		return target

	def close(self) -> None:
		"""Releases the connection (the rest of the PDF, if any, is not read)."""
		self._response.release_conn()

	def __enter__(self) -> RenderedPdf:
		return self

	def __exit__(self, *_: object) -> None:
		self.close()


class SculdocClient:
	"""Client of the Sculdoc API, authenticated by an API key of the organization.

	Use it as a context manager, or call `close()`, to release its connection pool.

	Args:
		base_url: Origin of the API without the `/v1` prefix, which the client adds, e.g. `https://sculdoc.com`.
		api_key: API key of the organization, sent in the `x-api-key` header.
		on_warning: Called with each warning of the API (e.g. `version.latest`). By default, warnings go through the
			`warnings` module with the category `SculdocWarning`, shown once per call site.
		timeout: Connect and read timeout of each request, in seconds.

	Attributes:
		sign: Sculdoc Sign: PDF documents sent for signature, their follow-up and the verification of signed PDFs
			(an API key with `sign` access).

	Example:
		>>> with SculdocClient('https://sculdoc.com', os.environ['SCULDOC_API_KEY']) as client:
		...     with client.render('invoice', 3, {'number': 'INV-0042'}) as pdf:
		...         pdf.save('invoice.pdf')
	"""

	def __init__(
		self,
		base_url: str,
		api_key: str,
		*,
		on_warning: Callable[[ApiWarning], None] | None = None,
		timeout: float = 60.0,
	) -> None:
		self._base = f'{base_url.rstrip("/")}/v1'
		self._api_key = api_key
		self._timeout = float(timeout)  # the generated operations want a float
		self._on_warning = on_warning or _report
		self._client = ApiClient(Configuration(host=self._base, api_key={'apiKey': api_key}))
		self._client.user_agent = f'sculdoc-client-python/{__version__}'
		self._renders = RendersApi(self._client)
		self._jobs = JobsApi(self._client)
		self._previews = PreviewsApi(self._client)
		self._templates = TemplatesApi(self._client)
		self._versions = VersionsApi(self._client)
		self.sign = Sign(self)

	def close(self) -> None:
		"""Releases the connection pool of the client."""
		self._client.rest_client.pool_manager.clear()

	def __enter__(self) -> SculdocClient:
		return self

	def __exit__(
		self, _type: type[BaseException] | None, _value: BaseException | None, _tb: TracebackType | None
	) -> None:
		self.close()

	def _warn(self, items: list[ApiWarning] | None) -> None:
		for w in items or []:
			self._on_warning(w)

	def _call(self, operation: Callable[..., T], *args: Any, **kwargs: Any) -> T:
		"""A generated operation, its errors typed."""
		try:
			return operation(*args, _request_timeout=self._timeout, **kwargs)
		except ApiException as e:
			raise error_from_response(e.status or 0, e.body, e.headers) from None

	# ---- renders ----------------------------------------------------------------------------------------------------

	def render(
		self,
		template: str,
		version: VersionRef,
		data: Any = None,
		*,
		sample: str | None = None,
		profile: Literal['standard', 'archive', 'accessible'] | None = None,
		locale: str | None = None,
		seal: bool | SealLevel | Mapping[str, Any] | None = None,
		retention: Retention | None = None,
		idempotency_key: str | None = None,
	) -> RenderedPdf:
		"""Renders one document synchronously; the PDF is streamed.

		Larger documents and batches go through jobs (`run_job`).

		Args:
			template: Slug or id of the template.
			version: Version number (pin it in production), or `'latest'`.
			data: Data following the contract of the version: a `dict`, an object exposing `to_dict()` (types
				generated by `sculdoc sdk generate --lang python`) or a pydantic model.
			sample: Name of a sample of the version, instead of `data`.
			profile: Output profile: `standard` (default), `archive` (PDF/A) or `accessible` (PDF/UA).
			locale: Locale of the document, e.g. `en-GB` (the locale of the template by default): formats of dates,
				numbers and amounts.
			seal: Advanced electronic seal of the organization: `True`, a level (`'b-t'`, `'b-lta'`) or a mapping.
			retention: How long the PDF is kept (the setting of the organization by default): `'none'` (never
				stored), `'until_download'` (this response is its download), a number of days, or a mapping.
			idempotency_key: A replay within 24 hours returns the first render instead of rendering again.

		Returns:
			The PDF as a stream, with its render id, version, page count, digest and applied retention.

		Raises:
			ValidationError: The data is refused by the contract (`issues` with JSON paths), the version is not
				pinned while the organization requires it, or the retention is refused (`retention.*`).
			GoneError: The replay of an idempotency key of a document not kept (`document.not_retained`, with
				`render`).
			SculdocApiError: Any other error of the API, typed by status.
		"""
		request: dict[str, Any] = {'template': template, 'version': version}
		for key, value in (
			('data', data),
			('sample', sample),
			('profile', profile),
			('locale', locale),
			('seal', _seal(seal)),
			('retention', _retention(retention)),
		):
			if value is not None:
				request[key] = value
		return self.render_request(request, idempotency_key=idempotency_key)

	def render_request(
		self, request: RenderRequest | Mapping[str, Any], *, idempotency_key: str | None = None
	) -> RenderedPdf:
		"""Renders a full `RenderRequest` (model or mapping) synchronously; the PDF is streamed.

		See `render` for the fields, the result and the errors.
		"""
		body = _request_body(request)
		RenderRequest.from_dict(body)  # checked like the generated operations check their arguments
		response = self._post('/renders', body, accept='application/pdf', idempotency_key=idempotency_key)
		resolved = response.headers.get('x-sculdoc-version-resolved')
		found = _warnings_of_header(response.headers.get('x-sculdoc-warning'), resolved)
		self._warn(found)
		pages = response.headers.get('x-sculdoc-pages')
		return RenderedPdf(
			response,
			render_id=response.headers.get('x-sculdoc-render-id', ''),
			version=int(resolved) if resolved and resolved.isdigit() else None,
			pages=int(pages) if pages and pages.isdigit() else None,
			sha256=response.headers.get('x-sculdoc-pdf-sha256') or None,
			warnings=found,
			retention=response.headers.get('x-sculdoc-retention') or None,
		)

	def _post(
		self, path: str, body: dict[str, Any], *, accept: str, idempotency_key: str | None
	) -> urllib3.BaseHTTPResponse:
		"""POST of a request body as built by `_request_body`, through the connection pool of the generated client;
		the response is left unread (streamed)."""
		headers = {
			'x-api-key': self._api_key,
			'accept': accept,
			'content-type': 'application/json',
			'user-agent': self._client.user_agent,
		}
		if idempotency_key:
			headers['idempotency-key'] = idempotency_key
		response = self._client.rest_client.pool_manager.request(
			'POST',
			f'{self._base}{path}',
			body=json.dumps(self._client.sanitize_for_serialization(body)).encode('utf-8'),
			headers=headers,
			preload_content=False,
			timeout=urllib3.Timeout(connect=self._timeout, read=self._timeout),
		)
		if response.status >= 300:
			try:
				raise error_from_response(response.status, response.read(), response.headers)
			finally:
				response.release_conn()
		return response

	def _send(self, method: str, path: str, *, body: bytes | None = None, content_type: str | None = None) -> bytes:
		"""A request of a JSON response through the connection pool of the generated client, its errors typed; used
		where the generated operations do not fit (multipart uploads, bodies without the defaults of the models)."""
		headers = {'x-api-key': self._api_key, 'accept': 'application/json', 'user-agent': self._client.user_agent}
		if content_type:
			headers['content-type'] = content_type
		response = self._client.rest_client.pool_manager.request(
			method,
			f'{self._base}{path}',
			body=body,
			headers=headers,
			preload_content=False,
			timeout=urllib3.Timeout(connect=self._timeout, read=self._timeout),
		)
		try:
			data = response.read()
		finally:
			response.release_conn()
		if response.status >= 300:
			raise error_from_response(response.status, data, response.headers)
		return data

	def _send_json(self, method: str, path: str, body: Any) -> bytes:
		"""`_send` of a JSON body, sent as given."""
		return self._send(method, path, body=json.dumps(body).encode('utf-8'), content_type='application/json')

	def get_render(self, render_id: str) -> RenderDetail:
		"""Details of a render: template, version, status, pages, digest, warnings."""
		return self._call(self._renders.get_render, render_id)

	def get_document(self, document_id: str) -> Document:
		"""Time-limited signed URL of a stored PDF; a document kept until its first download has a link of the API
		served once.

		Args:
			document_id: Id of a render, or of an item of a batch.

		Raises:
			GoneError: The document is deleted (`document.expired`) or not kept (`document.not_retained`, with
				`render`).
		"""
		return self._call(self._renders.get_document, document_id)

	# ---- jobs -------------------------------------------------------------------------------------------------------

	def submit_job(self, request: JobRequest | Mapping[str, Any], *, idempotency_key: str | None = None) -> JobAccepted:
		"""Submits an asynchronous job: one document, or a batch (`items`) of documents of the same version.

		Returns at once. Poll with `wait_for_job`, or pass a `callbackUrl` in the request to be notified when the job
		ends (signed like a webhook).

		Args:
			request: A `JobRequest` model or mapping: `template`, `version`, then `data` or `sample`, or `items` and
				`output` (`zip` by default, `merged` or `separate`); `retention` as in `render` (`'none'` excepted).
			idempotency_key: A replay within 24 hours returns the first job instead of submitting another one.
		"""
		body = _request_body(request)
		JobRequest.from_dict(body)  # checked like the generated operations check their arguments
		response = self._post('/jobs', body, accept='application/json', idempotency_key=idempotency_key)
		try:
			job = JobAccepted.from_json(response.read().decode('utf-8'))
		finally:
			response.release_conn()
		self._warn(job.warnings)
		return job

	def get_job(self, job_id: str) -> Job:
		"""Current state of a job."""
		return self._call(self._jobs.get_job, job_id)

	def wait_for_job(
		self, job_id: str, *, timeout: float = 600, initial_delay: float = 0.5, max_delay: float = 15
	) -> Job:
		"""Polls a job with exponential backoff until it ends.

		Args:
			job_id: Id of the job.
			timeout: Seconds to wait at most.
			initial_delay: Seconds before the second poll, doubled after each poll.
			max_delay: Upper bound of the delay between polls, in seconds.

		Returns:
			The succeeded job.

		Raises:
			JobFailedError: The job failed (`error.job.error` tells why).
			JobTimeoutError: The job did not end within `timeout` (it goes on).
		"""
		deadline = time.monotonic() + timeout
		delay = initial_delay
		while True:
			job = self.get_job(job_id)
			if job.status == 'succeeded':
				return job
			if job.status == 'failed':
				raise JobFailedError(job)
			left = deadline - time.monotonic()
			if left <= 0:
				raise JobTimeoutError(job)
			time.sleep(min(delay, left))
			delay = min(delay * 2, max_delay)

	def run_job(
		self,
		request: JobRequest | Mapping[str, Any],
		*,
		idempotency_key: str | None = None,
		timeout: float = 600,
		initial_delay: float = 0.5,
		max_delay: float = 15,
	) -> Job:
		"""Submits a job and waits for it to end: `submit_job`, then `wait_for_job`."""
		job = self.submit_job(request, idempotency_key=idempotency_key)
		return self.wait_for_job(job.id, timeout=timeout, initial_delay=initial_delay, max_delay=max_delay)

	def job_items(
		self,
		job_id: str,
		*,
		status: Literal['queued', 'running', 'succeeded', 'failed'] | None = None,
		limit: int | None = None,
		cursor: str | None = None,
	) -> ListJobItems200Response:
		"""One page of the documents of a batch, with their render and their error.

		Args:
			job_id: Id of the job.
			status: Only the items in this status.
			limit: Page size (100 by default, 1000 at most).
			cursor: `next_cursor` of the previous page; `next_cursor` is `None` on the last page.
		"""
		return self._call(self._jobs.list_job_items, job_id, status=status, limit=limit, cursor=cursor)

	def job_output(self, job_id: str) -> JobOutput:
		"""Time-limited signed URL of the ZIP archive or of the merged PDF of a succeeded batch."""
		return self._call(self._jobs.get_job_output, job_id)

	# ---- contracts --------------------------------------------------------------------------------------------------

	def validate(self, template: str, version: VersionRef, data: Any) -> Validation:
		"""Checks data against the contract of a version, without rendering.

		Returns:
			The report: `valid`, and `issues` with their JSON paths.
		"""
		request = ValidateRequest.from_dict({'template': template, 'version': version, 'data': _jsonable(data)})
		result = self._call(self._previews.validate, request)
		self._warn(result.warnings)
		return result

	def templates(self, folder_id: str | None = None) -> list[Template]:
		"""Templates of the organization, or of one folder."""
		return self._call(self._templates.list_templates, folder_id=folder_id).templates

	def versions(self, template: str) -> list[VersionSummary]:
		"""Versions of a template, with their status and changelog."""
		return self._call(self._versions.list_versions, template).versions

	def version(self, template: str, ref: VersionRef) -> Version:
		"""One version of a template (a number, or `'latest'`)."""
		return self._call(self._versions.get_version, template, str(ref))

	def schema(self, template: str, ref: VersionRef) -> dict[str, Any]:
		"""Data contract of a version, as a JSON Schema 2020-12 document."""
		return dict(self._call(self._versions.get_version_schema, template, str(ref)))
