"""Official Python client of the Sculdoc API: PDF renders, jobs and batches, data contracts, Sculdoc Sign, webhooks.

Start with `SculdocClient` (`SculdocClient.sign` for Sculdoc Sign); errors derive from `SculdocError`, and
`verify_webhook` checks webhook deliveries. The
request and response models are generated from the OpenAPI document of the API (`sculdoc_client.models`).

Documentation: https://sculdoc.com/en/docs/integration
"""

from ._generated import models
from ._generated.models.batch_item import BatchItem
from ._generated.models.document import Document
from ._generated.models.job import Job
from ._generated.models.job_accepted import JobAccepted
from ._generated.models.job_item import JobItem
from ._generated.models.job_output import JobOutput
from ._generated.models.job_request import JobRequest
from ._generated.models.render_detail import RenderDetail
from ._generated.models.render_request import RenderRequest
from ._generated.models.sign_envelope import SignEnvelope
from ._generated.models.sign_envelope_create import SignEnvelopeCreate
from ._generated.models.sign_envelope_detail import SignEnvelopeDetail
from ._generated.models.sign_envelope_placed import SignEnvelopePlaced
from ._generated.models.sign_envelope_status import SignEnvelopeStatus
from ._generated.models.sign_field_input import SignFieldInput
from ._generated.models.sign_guide import SignGuide
from ._generated.models.sign_overview import SignOverview
from ._generated.models.sign_recipient_input import SignRecipientInput
from ._generated.models.sign_recipient_url import SignRecipientUrl
from ._generated.models.sign_verification import SignVerification
from ._generated.models.template import Template
from ._generated.models.validation import Validation
from ._generated.models.version import Version
from ._generated.models.version_summary import VersionSummary
from ._generated.models.warning import Warning as ApiWarning
from .client import RenderedPdf, Retention, SculdocClient, SculdocWarning, VersionRef, __version__
from .errors import (
	AuthenticationError,
	BadRequestError,
	ConflictError,
	GoneError,
	Issue,
	JobFailedError,
	JobTimeoutError,
	NotFoundError,
	PermissionDeniedError,
	RateLimitError,
	SculdocApiError,
	SculdocError,
	ValidationError,
	WebhookSignatureError,
)
from .sign import PdfSource, Sign, SignDocumentVersion
from .webhooks import SIGN_EVENT_TYPES, SIGNATURE_HEADER, SignWebhookData, WebhookEvent, is_sign_event, verify_webhook

__all__ = [
	'SIGNATURE_HEADER',
	'SIGN_EVENT_TYPES',
	'ApiWarning',
	'AuthenticationError',
	'BadRequestError',
	'BatchItem',
	'ConflictError',
	'Document',
	'GoneError',
	'Issue',
	'Job',
	'JobAccepted',
	'JobFailedError',
	'JobItem',
	'JobOutput',
	'JobRequest',
	'JobTimeoutError',
	'NotFoundError',
	'PermissionDeniedError',
	'RateLimitError',
	'RenderDetail',
	'RenderRequest',
	'PdfSource',
	'RenderedPdf',
	'Retention',
	'SculdocApiError',
	'SculdocClient',
	'SculdocError',
	'SculdocWarning',
	'Sign',
	'SignDocumentVersion',
	'SignEnvelope',
	'SignEnvelopeCreate',
	'SignEnvelopeDetail',
	'SignEnvelopePlaced',
	'SignEnvelopeStatus',
	'SignFieldInput',
	'SignGuide',
	'SignOverview',
	'SignRecipientInput',
	'SignRecipientUrl',
	'SignVerification',
	'SignWebhookData',
	'Template',
	'Validation',
	'ValidationError',
	'Version',
	'VersionRef',
	'VersionSummary',
	'WebhookEvent',
	'WebhookSignatureError',
	'__version__',
	'is_sign_event',
	'models',
	'verify_webhook',
]
