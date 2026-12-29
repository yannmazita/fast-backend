# src.common.utils.gcs_client
import re
from asyncio import Semaphore, gather, get_running_loop, to_thread
from collections.abc import AsyncIterator, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import timedelta
from time import time
from uuid import UUID

import structlog
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.api_core.retry import Retry
from google.auth import compute_engine, impersonated_credentials
from google.auth import default as auth_default
from google.auth.credentials import Credentials
from google.auth.transport.requests import Request
from google.cloud.storage import Blob, Bucket, Client

from src.common.utils.image_metadata import InvalidImageError, strip_metadata
from src.common.utils.settings import settings
from src.core.exceptions import BadRequestError
from src.core.types import ALLOWED_IMAGE_TYPES

logger = structlog.get_logger(__name__)

# Browser uploads land here, and only the API copies them out. The bucket needs a
# lifecycle rule that deletes leftovers under this prefix, e.g. after a day.
TEMPORARY_UPLOAD_PREFIX = "tmp/"

# Each upload being cleaned is held in memory, on an instance with 512 MB.
_MAX_PARALLEL_CLEANUPS = 2

_EXTENSIONS = "|".join(re.escape(ext) for ext in ALLOWED_IMAGE_TYPES.values())
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"


def _signing_credentials(credentials: Credentials) -> Credentials:
    """Return credentials that can sign URLs.

    Cloud Run provides only an access token, without a private key. The runtime
    service account needs the Service Account Token Creator role on itself, so
    that signatures can come from the IAM signBlob API.
    """
    if not isinstance(credentials, compute_engine.Credentials):
        return credentials

    credentials.refresh(Request())  # the account's email is unknown before this
    return impersonated_credentials.Credentials(
        source_credentials=credentials,
        target_principal=credentials.service_account_email,
        target_scopes=["https://www.googleapis.com/auth/cloud-platform"],
    )


def temporary_upload_blob_name(folder: str, object_id: UUID, extension: str) -> str:
    """Return the temporary object name a browser upload is signed for."""
    return f"{TEMPORARY_UPLOAD_PREFIX}{folder}/{object_id}{extension}"


class GCSClient:
    """Client for interacting with Google Cloud Storage (GCS).

    This class provides a lazily initialized Storage client and exposes
    convenience methods for:

    - Generating V4 signed upload URLs.
    - Deleting uploaded objects.
    - Validating uploaded images and promoting them from the temporary
      prefix to their permanent name.

    Authentication relies on Application Default Credentials (ADC). When
    running on Cloud Run, credentials are automatically provided by the
    attached service account. During local development, credentials can be
    supplied using `gcloud auth application-default login` or the
    `GOOGLE_APPLICATION_CREDENTIALS` environment variable.
    """

    def __init__(self) -> None:
        """Initialize the GCS client wrapper."""
        self._client: Client | None = None
        self._signing_credentials: Credentials | None = None
        self._bucket: Bucket | None = None
        # Separate from the default pool, which has five threads on one CPU.
        self._signing_threads = ThreadPoolExecutor(
            max_workers=16, thread_name_prefix="sign-url"
        )
        self._download_urls: dict[str, tuple[str, float]] = {}  # URL, reuse until
        self._cleanup_slots = Semaphore(_MAX_PARALLEL_CLEANUPS)
        self.bucket_name = settings.uploads_gcs_bucket_name

    def _get_client(self) -> Client:
        """Return the lazily initialized GCS client.

        The client authenticates using Application Default Credentials (ADC).

        On Cloud Run, these are the attached service account's; URLs are
        signed through IAM (see `_signing_credentials`).

        During local development, if
        `gcs_impersonate_service_account_email` is configured, ADC are
        exchanged for impersonated service account credentials so V4 signed
        URLs can be generated without using a service account key.
        """
        if self._client is None:
            credentials, project = auth_default()

            if settings.gcs_impersonate_service_account_email:
                credentials = impersonated_credentials.Credentials(
                    source_credentials=credentials,
                    target_principal=settings.gcs_impersonate_service_account_email,
                    target_scopes=[
                        "https://www.googleapis.com/auth/cloud-platform",
                    ],
                    lifetime=3600,
                )

                logger.info(
                    "Using impersonated GCP service account",
                    service_account=settings.gcs_impersonate_service_account_email,
                )

            self._signing_credentials = _signing_credentials(credentials)
            client = Client(
                project=project,
                credentials=credentials,
            )
            self._bucket = client.bucket(self.bucket_name)
            # Last: other threads treat the client as ready once this is set.
            self._client = client

            logger.info(
                "Initialized GCS client",
                bucket=self.bucket_name,
                project=project,
            )

        return self._client

    @property
    def client(self) -> Client:
        """Return the authenticated GCS client."""
        return self._get_client()

    @property
    def bucket(self) -> Bucket:
        """Return the configured GCS bucket."""
        self._get_client()
        assert self._bucket is not None
        return self._bucket

    def generate_upload_presigned_url(
        self,
        blob_name: str,
        content_type: str,
    ) -> str:
        """Generate a V4 signed URL for uploading an object.

        The generated URL allows clients to upload a single object directly
        to Google Cloud Storage using an HTTP PUT request.

        Args:
            blob_name: Destination object path inside the bucket.
            content_type: MIME type expected for the uploaded object.

        Returns:
            A signed upload URL.
        """
        blob = self.bucket.blob(blob_name)

        url = blob.generate_signed_url(
            version="v4",
            expiration=timedelta(minutes=settings.upload_url_expiration_minutes),
            method="PUT",
            content_type=content_type,
            credentials=self._signing_credentials,
        )

        logger.debug(
            "Generated upload signed URL",
            blob=blob_name,
        )

        return url

    def delete_blob(self, blob_name: str) -> None:
        """Delete an object from the configured bucket.

        Args:
            blob_name: Path of the object to delete.
        """
        self.bucket.blob(blob_name).delete()

        logger.info(
            "Deleted blob",
            blob=blob_name,
        )

    async def promote_uploaded_image(self, blob_name: str, folder: str) -> str:
        """Validate a temporary upload and store a clean copy permanently.

        Only names the API itself issued for ``folder``
        (``tmp/{folder}/{uuid}{ext}``) are accepted, so a client cannot point
        a record at another object in the bucket. The copy has no hidden
        details, such as the place a photo was taken. The validated generation
        is read, so a second upload through the still-valid signed URL cannot
        replace the content after validation, and an existing permanent
        object is never overwritten.

        The temporary object is kept; use ``promoted_image`` to remove it once
        the record referencing the permanent name is committed.

        Args:
            blob_name: Temporary object name returned with the upload URL.
            folder: Feature folder the upload was issued for.

        Returns:
            The permanent object name (``{folder}/{uuid}{ext}``).

        Raises:
            BadRequestError: If the name, the object, its metadata or its
                content is not acceptable.
        """
        pattern = (
            rf"{re.escape(TEMPORARY_UPLOAD_PREFIX + folder)}/{_UUID}(?:{_EXTENSIONS})"
        )
        if not re.fullmatch(pattern, blob_name):
            raise BadRequestError("Invalid image reference.")

        final_name = blob_name.removeprefix(TEMPORARY_UPLOAD_PREFIX)
        source = await self._validate_uploaded_image(blob_name)

        try:
            async with self._cleanup_slots:
                await to_thread(self._store_clean_copy, source, final_name)
        except InvalidImageError as exc:
            raise BadRequestError(
                "Uploaded file is not a valid JPEG, PNG or WebP image."
            ) from exc
        except NotFound as exc:
            raise BadRequestError("Image file not found.") from exc
        except PreconditionFailed as exc:
            raise BadRequestError("Image upload has already been used.") from exc

        logger.info("Promoted uploaded image", source=blob_name, blob=final_name)
        return final_name

    def _store_clean_copy(self, source: Blob, final_name: str) -> None:
        # `source` carries its generation, so exactly that one is downloaded.
        content, content_type = strip_metadata(source.download_as_bytes())
        self.bucket.blob(final_name).upload_from_string(
            content, content_type=content_type, if_generation_match=0
        )

    @asynccontextmanager
    async def promoted_image(self, blob_name: str, folder: str) -> AsyncIterator[str]:
        """Promote an upload for the duration of a database write.

        Yields the permanent name. If the body raises, the permanent copy is
        removed and the temporary upload is kept, so the client can retry.
        Otherwise the temporary upload is removed (best effort: the lifecycle
        rule deletes leftovers).
        """
        final_name = await self.promote_uploaded_image(blob_name, folder)
        try:
            yield final_name
        except Exception:
            await self.delete_blob_quietly(final_name)
            raise
        await self.delete_blob_quietly(blob_name)

    async def _validate_uploaded_image(self, blob_name: str) -> Blob:
        """Return the uploaded object if it is an image within the size limit.

        Raises:
            BadRequestError: If validation fails.
        """
        blob = await to_thread(
            lambda: self.bucket.get_blob(blob_name, retry=Retry(deadline=5))
        )

        if blob is None:
            raise BadRequestError("Image file not found.")

        if not blob.content_type or not blob.content_type.startswith("image/"):
            raise BadRequestError("Uploaded file is not an image.")

        if blob.size and blob.size > settings.max_image_size:
            raise BadRequestError("Image exceeds maximum size.")

        logger.debug(
            "Validated uploaded image",
            blob=blob_name,
            generation=blob.generation,
        )

        return blob

    async def delete_blob_quietly(self, blob_name: str) -> None:
        """Delete an object, logging instead of raising on failure."""
        try:
            await to_thread(self.delete_blob, blob_name)
        except Exception:
            logger.warning("Could not delete blob", blob=blob_name, exc_info=True)

    def generate_download_signed_url(self, blob_name: str) -> str:
        """Generate a V4 signed URL for downloading an object.

        The generated URL allows clients to download a single object directly
        from Google Cloud Storage using an HTTP GET request.

        Args:
            blob_name: Object path inside the bucket.

        Returns:
            A signed download URL.
        """
        blob = self.bucket.blob(blob_name)

        url = blob.generate_signed_url(
            version="v4",
            expiration=timedelta(minutes=settings.download_url_expiration_minutes),
            method="GET",
            credentials=self._signing_credentials,
        )

        logger.debug(
            "Generated download signed URL",
            blob=blob_name,
        )

        return url

    async def generate_download_signed_urls(
        self, blob_names: Iterable[str]
    ) -> dict[str, str]:
        """Return download URLs for several objects.

        On Cloud Run every signature is a blocking request to Google, so new
        URLs are signed in parallel worker threads and reused for a third of
        their lifetime. A returned URL is therefore valid for at least two
        thirds of ``download_url_expiration_minutes``.

        Args:
            blob_names: Object paths inside the bucket.

        Returns:
            The signed download URL of each object.
        """
        self._get_client()  # initialize once, before the threads need it
        now = time()
        self._download_urls = {
            name: entry for name, entry in self._download_urls.items() if entry[1] > now
        }
        names = set(blob_names)
        urls = {
            name: self._download_urls[name][0]
            for name in names
            if name in self._download_urls
        }

        missing = list(names - urls.keys())
        loop = get_running_loop()
        signed = await gather(
            *(
                loop.run_in_executor(
                    self._signing_threads, self.generate_download_signed_url, name
                )
                for name in missing
            )
        )
        reuse_until = now + settings.download_url_expiration_minutes * 60 / 3
        for name, url in zip(missing, signed, strict=True):
            self._download_urls[name] = (url, reuse_until)
            urls[name] = url
        return urls


gcs_client = GCSClient()


def get_gcs_client() -> GCSClient:
    """FastAPI dependency: one client per process, so signed URLs are reused."""
    return gcs_client
