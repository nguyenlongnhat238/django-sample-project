from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.images import get_image_dimensions
from django.core.validators import FileExtensionValidator

validate_avatar_extension = FileExtensionValidator(["jpg", "jpeg", "png", "webp"])


def validate_avatar_size(file) -> None:
    if file.size > settings.AVATAR_MAX_BYTES:
        limit = settings.AVATAR_MAX_BYTES // (1024 * 1024)
        raise ValidationError(f"The image must not be larger than {limit} MB.")
    width, height = get_image_dimensions(file)
    if width and height and max(width, height) > settings.AVATAR_MAX_PIXELS:
        raise ValidationError(f"The image must not exceed {settings.AVATAR_MAX_PIXELS} pixels.")


AVATAR_VALIDATORS = [validate_avatar_extension, validate_avatar_size]
