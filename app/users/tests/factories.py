import functools
import secrets

import factory

from users.models import User


@functools.cache
def a_password() -> str:
    """Random on each run, so that no credential is stored in the repository."""
    return secrets.token_urlsafe(16)


class UserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User

    email = factory.Sequence(lambda n: f"person{n}@example.com")
    name = "Person"
    is_active = True

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        return model_class.objects.create_user(kwargs.pop("email"), a_password(), *args, **kwargs)
