"""How uploads move from the temporary prefix to their permanent name."""

from uuid import uuid4

import pytest

from src.common.utils.gcs_client import temporary_upload_blob_name
from src.common.utils.image_metadata import strip_metadata
from src.core.exceptions import BadRequestError
from tests.features.fake_gcs import FakeBucket, make_gcs_client
from tests.photos import PNG, SECRET, photo


def tmp_name(folder: str = "entities", ext: str = ".png") -> str:
    return temporary_upload_blob_name(folder, uuid4(), ext)


@pytest.fixture
def bucket() -> FakeBucket:
    return FakeBucket()


@pytest.fixture
def gcs(bucket):
    return make_gcs_client(bucket)


async def test_promote_stores_image_under_permanent_name(gcs, bucket):
    name = tmp_name()
    bucket.put(name)

    final = await gcs.promote_uploaded_image(name, "entities")

    assert final == name.removeprefix("tmp/")
    assert bucket.uploads == [final]
    assert bucket.objects[final].data == PNG
    assert name in bucket.objects  # removed only once the caller has committed


async def test_promote_removes_hidden_details(gcs, bucket):
    name = tmp_name(ext=".jpg")
    bucket.put(name, "image/jpeg", data=photo("JPEG"))

    final = await gcs.promote_uploaded_image(name, "entities")

    stored = bucket.objects[final]
    assert stored.content_type == "image/jpeg"
    assert SECRET not in stored.data
    assert stored.data == strip_metadata(photo("JPEG"))[0]


async def test_promote_stores_the_real_content_type(gcs, bucket):
    name = tmp_name(ext=".jpg")
    bucket.put(name, "image/jpeg", data=PNG)  # a renamed file

    final = await gcs.promote_uploaded_image(name, "entities")

    assert bucket.objects[final].content_type == "image/png"


async def test_promote_rejects_content_that_is_not_an_image(gcs, bucket):
    name = tmp_name()
    bucket.put(name, data=b"<script>alert(1)</script>")

    with pytest.raises(BadRequestError, match="not a valid JPEG, PNG or WebP"):
        await gcs.promote_uploaded_image(name, "entities")

    assert bucket.uploads == []
    assert name in bucket.objects


@pytest.mark.parametrize(
    "name",
    [
        "",
        "entities/uploads/{id}.png",  # legacy permanent name
        "entities/{id}.png",  # someone else's stored image
        "tmp/templates/{id}.png",  # other feature
        "tmp/entities/{id}.gif",  # unsupported extension
        "tmp/entities/{id}",
        "tmp/entities/not-a-uuid.png",
        "tmp/entities/{upper}.png",
        "tmp/entities/../entities/{id}.png",
        "tmp/entities/{id}.png/x.png",
        "tmp/entities/{id}.png\n",
        "/tmp/entities/{id}.png",
    ],
)
async def test_promote_rejects_unexpected_names_before_touching_storage(
    gcs, bucket, name
):
    object_id = uuid4()
    name = name.format(id=object_id, upper=str(object_id).upper())
    bucket.put(name)

    with pytest.raises(BadRequestError, match="Invalid image reference"):
        await gcs.promote_uploaded_image(name, "entities")

    assert bucket.uploads == []


@pytest.mark.parametrize(
    ("content_type", "size", "message"),
    [
        (None, None, "Image file not found"),
        ("text/html", 10, "not an image"),
        ("image/png", 10 * 1024 * 1024 + 1, "exceeds maximum size"),
    ],
)
async def test_failed_validation_leaves_temporary_object_for_lifecycle(
    gcs, bucket, content_type, size, message
):
    name = tmp_name()
    if content_type:
        bucket.put(name, content_type=content_type, size=size)

    with pytest.raises(BadRequestError, match=message):
        await gcs.promote_uploaded_image(name, "entities")

    assert bucket.uploads == []
    assert bucket.deleted == []


async def test_promote_never_overwrites_an_existing_permanent_object(gcs, bucket):
    name = tmp_name()
    bucket.put(name)
    existing = bucket.put(name.removeprefix("tmp/"))

    with pytest.raises(BadRequestError, match="already been used"):
        await gcs.promote_uploaded_image(name, "entities")

    assert bucket.objects[existing.name] is existing


async def test_promote_rejects_object_replaced_after_validation(gcs, bucket):
    name = tmp_name()
    bucket.put(name)
    original_get = bucket.get_blob

    def get_then_replace(*args, **kwargs):
        blob = original_get(*args, **kwargs)
        bucket.put(name)  # a second PUT through the still-valid signed URL
        return blob

    bucket.get_blob = get_then_replace  # type: ignore[method-assign]

    with pytest.raises(BadRequestError, match="Image file not found"):
        await gcs.promote_uploaded_image(name, "entities")

    assert name.removeprefix("tmp/") not in bucket.objects


async def test_promoted_image_deletes_temporary_object_after_success(gcs, bucket):
    name = tmp_name()
    bucket.put(name)

    async with gcs.promoted_image(name, "entities") as final:
        assert final in bucket.objects

    assert name not in bucket.objects
    assert final in bucket.objects


async def test_promoted_image_removes_copy_when_caller_fails(gcs, bucket):
    name = tmp_name()
    bucket.put(name)

    with pytest.raises(RuntimeError, match="boom"):
        async with gcs.promoted_image(name, "entities") as final:
            raise RuntimeError("boom")

    assert final not in bucket.objects
    assert name in bucket.objects  # the client can retry with the same upload


async def test_promoted_image_tolerates_temporary_delete_failure(gcs, bucket):
    name = tmp_name()
    bucket.put(name)
    bucket.fail_deletes = True

    async with gcs.promoted_image(name, "entities") as final:
        pass

    assert final in bucket.objects  # lifecycle rule removes the tmp/ copy
