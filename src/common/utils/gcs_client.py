# src.common.utils.gcs_client
from asyncio import to_thread
from datetime import timedelta
from urllib.parse import urlparse

import structlog
from google.api_core.retry import Retry
from google.cloud.storage import Bucket, Client
from pydantic import HttpUrl

from src.common.utils.settings import settings
from src.core.exceptions import BadRequestError

logger = structlog.get_logger(__name__)


class GCSClient:
    """Client for interacting with Google Cloud Storage (GCS).

    This class provides a lazily initialized Storage client and exposes
    convenience methods for:

    - Generating V4 signed upload URLs.
    - Deleting uploaded objects.
    - Validating uploaded image URLs.
    - Validating uploaded image metadata.

    Authentication relies on Application Default Credentials (ADC). When
    running on Cloud Run, credentials are automatically provided by the
    attached service account. During local development, credentials can be
    supplied using `gcloud auth application-default login` or the
    `GOOGLE_APPLICATION_CREDENTIALS` environment variable.
    """

    def __init__(self) -> None:
        """Initialize the GCS client wrapper."""
        self._client: Client | None = None
        self._bucket: Bucket | None = None
        self.bucket_name = settings.uploads_gcs_bucket_name

    def _get_client(self) -> Client:
        """Return the lazily initialized GCS client.

        The client uses Application Default Credentials (ADC), allowing the
        same code to run locally and on Cloud Run without modification.

        Returns:
            An authenticated Google Cloud Storage client.
        """
        if self._client is None:
            self._client = Client()
            self._bucket = self._client.bucket(self.bucket_name)

            logger.info(
                "Initialized GCS client",
                bucket=self.bucket_name,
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

    def validate_and_extract_blob_name(self, image_url: HttpUrl) -> str:
        """Validate an uploaded image URL and extract its blob name.

        Ensures that the provided URL belongs to the configured upload bucket
        (or custom asset domain) before extracting the object path.

        Args:
            image_url: Public URL of an uploaded image.

        Returns:
            The corresponding GCS blob name.

        Raises:
            BadRequestError:
                If the URL does not belong to the configured asset domain or
                does not reference a valid object.
        """
        expected = urlparse(str(settings.gcs_asset_base_url))
        actual = urlparse(str(image_url))

        if (
            actual.scheme != expected.scheme
            or actual.netloc != expected.netloc
            or not actual.path.startswith(f"{expected.path}/")
        ):
            raise BadRequestError(
                "Invalid image URL. Must belong to the configured upload bucket."
            )

        blob_name = actual.path.removeprefix(f"{expected.path}/")

        if not blob_name:
            raise BadRequestError("Invalid image URL.")

        return blob_name

    async def validate_uploaded_image(self, image_url: HttpUrl) -> str:
        """Validate an uploaded image stored in Google Cloud Storage.

        Validation includes:

        - The URL belongs to the configured asset domain.
        - The object exists.
        - The object is an image.
        - The object does not exceed the configured maximum size.

        Args:
            image_url: Public URL of the uploaded image.

        Returns:
            The validated GCS blob name.

        Raises:
            BadRequestError:
                If validation fails.
        """
        blob_name = self.validate_and_extract_blob_name(image_url)

        blob = self.bucket.blob(blob_name)

        exists = await to_thread(
            lambda: blob.exists(
                retry=Retry(deadline=5),
            )
        )

        if not exists:
            raise BadRequestError("Image file not found.")

        await to_thread(
            lambda: blob.reload(
                retry=Retry(deadline=5),
            )
        )

        if not blob.content_type or not blob.content_type.startswith("image/"):
            raise BadRequestError("Uploaded file is not an image.")

        if blob.size and blob.size > settings.max_image_size:
            raise BadRequestError("Image exceeds maximum size.")

        logger.debug(
            "Validated uploaded image",
            blob=blob_name,
        )

        return blob_name


gcs_client = GCSClient()
