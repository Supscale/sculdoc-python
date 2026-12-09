"""End-to-end tour of the client against a Sculdoc API.

Validates data against the contract of a pinned version, renders it, renders a batch of two documents as a ZIP
archive, then handles a typed error.

	SCULDOC_API_KEY  API key of the organization (required)
	SCULDOC_URL      origin of the API (default https://sculdoc.com)
	SCULDOC_TEMPLATE slug of a published template (default certificate)
	SCULDOC_VERSION  version number to pin (default 1)
	SCULDOC_DATA     JSON file with data following the contract of that version (required)
	SCULDOC_OUT      directory of the rendered PDF (default: the current directory)

	python examples/render_certificate.py
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

from sculdoc_client import SculdocClient, ValidationError


def env(name: str, default: str | None = None) -> str:
	value = os.environ.get(name) or default
	if value is None:
		raise SystemExit(f'{name} is required')
	return value


def main() -> None:
	template = env('SCULDOC_TEMPLATE', 'certificate')
	version = int(env('SCULDOC_VERSION', '1'))
	data = json.loads(Path(env('SCULDOC_DATA')).read_text(encoding='utf-8'))

	# region sample
	client = SculdocClient(env('SCULDOC_URL', 'https://sculdoc.com'), env('SCULDOC_API_KEY'))
	# endregion

	# 1. Dry run: the data is checked against the contract of the version, every issue with its JSON path
	report = client.validate(template, version, data)
	if not report.valid:
		for issue in report.issues:
			print(f'{issue.path}: {issue.message}', file=sys.stderr)
		sys.exit(1)
	print(f'data valid for {template} v{version}')

	# 2. Synchronous render of the pinned version (production callers never render `latest`)
	# region sample
	with client.render(template, version, data) as pdf:
		file = pdf.save(Path(env('SCULDOC_OUT', '.')) / f'{template}-v{version}.pdf')
	# endregion
	print(f'render {pdf.render_id}: {pdf.pages} page(s), sha256 {pdf.sha256} -> {file}')

	# 3. Batch of two documents in one ZIP archive, polled with exponential backoff; the idempotency key makes a
	#    retry of this call return the same job
	job = client.run_job(
		{
			'template': template,
			'version': version,
			'items': [{'data': data, 'filename': 'first.pdf'}, {'data': data, 'filename': 'second.pdf'}],
			'output': 'zip',
		},
		idempotency_key=f'example-{uuid.uuid4()}',
	)
	archive = client.job_output(job.id)
	print(f'job {job.id}: {archive.content_type}, {archive.size} bytes, {archive.url}')

	# 4. Typed errors: data the contract refuses is a ValidationError (422) with its stable code and issues
	try:
		client.render(template, version, {}).close()
	except ValidationError as e:
		print(f'refused as expected: {e.status} {e.code}, {len(e.issues)} issue(s), request {e.request_id}')
	else:
		raise SystemExit('empty data should have been refused')
	finally:
		client.close()  # releases the connection pool (or use the client as a context manager)


if __name__ == '__main__':
	main()
