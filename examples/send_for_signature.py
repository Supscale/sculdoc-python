"""Tour of Sculdoc Sign against a Sculdoc API.

Renders a document and sends it for signature by its render id, uploads a PDF whose anchors place the fields, sends
it, hands a signing URL to a recipient, verifies a PDF, then cancels both envelopes and handles a typed error. Two
keys: one of access `render` renders, one of access `sign` sends.

	SCULDOC_API_KEY  API key of access `render` (or `publish`) of the organization (required)
	SCULDOC_SIGN_KEY API key of access `sign` of the same organization (required)
	SCULDOC_URL      origin of the API (default https://sculdoc.com)
	SCULDOC_TEMPLATE slug of a published template (default certificate)
	SCULDOC_VERSION  version number to pin (default 1)
	SCULDOC_DATA     JSON file with data following the contract of that version (required)
	SCULDOC_SIGN_PDF PDF with the anchors {{sign:client}} and {{sign:provider}} (required: the
		examples/sign/service-agreement.pdf of the repository)

	python examples/send_for_signature.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from sculdoc_client import ConflictError, SculdocClient


def env(name: str, default: str | None = None) -> str:
	value = os.environ.get(name) or default
	if value is None:
		raise SystemExit(f'{name} is required')
	return value


def main() -> None:
	base_url = env('SCULDOC_URL', 'https://sculdoc.com')
	# region sample
	# one key renders, the other sends for signature
	renderer = SculdocClient(base_url, env('SCULDOC_API_KEY'))
	sculdoc = SculdocClient(base_url, env('SCULDOC_SIGN_KEY'))
	# endregion

	# 1. Generate, then have it signed: the stored PDF of a render is sent as it is (a page of signatures is added
	#    for the signer no field places); the `simple` preset verifies the signer by the link e-mailed to them
	template = env('SCULDOC_TEMPLATE', 'certificate')
	version = int(env('SCULDOC_VERSION', '1'))
	data = json.loads(Path(env('SCULDOC_DATA')).read_text(encoding='utf-8'))
	# region sample
	rendered = renderer.render(template, version, data)
	from_render = sculdoc.sign.from_render(
		rendered.render_id,
		title=f'{template} v{version}',
		recipients=[{'key': 'client', 'name': 'Ada Example', 'email': 'ada@example.com', 'preset': 'simple'}],
		send=True,
	)
	# endregion
	rendered.read()
	print(f'envelope {from_render.id} (render {rendered.render_id}): {from_render.status.value}')

	# 2. Upload a PDF: its anchors place the fields of each recipient by its key; the client also confirms a code
	#    e-mailed to them, and only the evidence is kept once the envelope is closed (`keep_documents=False`)
	draft = sculdoc.sign.create(
		Path(env('SCULDOC_SIGN_PDF')),
		'service-agreement.pdf',
		title='Service agreement',
		document_type='service-agreement',
		recipients=[
			{
				'key': 'client',
				'name': 'Ada Example',
				'email': 'ada@example.com',
				'verifications': ['email_link', 'email_code'],
			},
			{'key': 'provider', 'name': 'Grace Example', 'email': 'grace@example.com', 'preset': 'simple'},
		],
		keep_documents=False,
	)
	for r in draft.recipients:
		fields = [f'{f.type.value} ({f.source})' for f in draft.fields if f.recipient_id == r.id]
		verifications = '+'.join(v.value for v in r.verifications)
		print(f'  {r.key}: level {r.level.value}, {verifications}, fields {", ".join(fields)}')

	# 3. Send the draft, then hand a signing URL (one hour) to a recipient your application identified itself
	sent = sculdoc.sign.send(draft.id)
	provider = next((r for r in sent.recipients if r.key == 'provider'), None)
	if provider is None:
		raise SystemExit('no provider in the envelope')
	link = sculdoc.sign.signing_url(sent.id, provider.id)
	print(
		f'envelope {sent.id}: {sent.status.value}, signing URL of {provider.name} until {link.expires_at.isoformat()}'
	)
	detail = sculdoc.sign.get(sent.id)
	print(f'journal: {len(detail.events)} event(s), chain {"valid" if detail.chain.valid else "BROKEN"}')

	# 4. Public verification of a PDF (anyone may call it): the document to sign carries no signature yet
	prepared = sculdoc.sign.document(sent.id, 'prepared')
	verification = sculdoc.sign.verify(prepared, 'service-agreement.pdf')
	print(f'verification of the document to sign: {verification.verdict}')

	# 5. Cancel both envelopes; a canceled envelope cannot be sent again: a ConflictError with its stable code
	for envelope_id in (from_render.id, sent.id):
		sculdoc.sign.cancel(envelope_id, 'Example')
	try:
		sculdoc.sign.send(sent.id)
	except ConflictError as e:
		print(f'refused as expected: {e.status} {e.code}, request {e.request_id}')
	else:
		raise SystemExit('a canceled envelope should not be sent')
	finally:
		renderer.close()  # releases the connection pools (or use the clients as context managers)
		sculdoc.close()


if __name__ == '__main__':
	main()
