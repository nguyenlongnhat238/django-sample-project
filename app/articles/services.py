import secrets

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.text import slugify

from articles.models import Article, Category
from core.exceptions import Conflict

SLUG_ATTEMPTS = 5


@transaction.atomic
def create_article(*, author, title: str, body: str, category: Category) -> Article:
    """Create a draft. The slug comes from the title and never changes afterwards."""
    base = slugify(title)[:200] or "article"
    slug = base
    for _ in range(SLUG_ATTEMPTS):
        try:
            with transaction.atomic():
                return Article.objects.create(
                    author=author, title=title, body=body, category=category, slug=slug
                )
        except IntegrityError:
            if not Article.objects.filter(slug=slug).exists():
                raise  # something else than the slug
            slug = f"{base}-{secrets.token_hex(3)}"
    raise Conflict("Could not build a unique address for this title. Try again.")


@transaction.atomic
def update_article(article: Article, changes: dict) -> Article:
    locked = Article.objects.select_for_update().get(pk=article.pk)
    for field in ("title", "body", "category"):
        if field in changes:
            setattr(locked, field, changes[field])
    locked.save(update_fields=[*changes, "updated_at"])
    return locked


@transaction.atomic
def publish_article(article: Article) -> Article:
    """Publishing twice keeps the first publication date."""
    locked = Article.objects.select_for_update(of=("self",)).with_related().get(pk=article.pk)
    if locked.status != Article.Status.PUBLISHED:
        locked.status = Article.Status.PUBLISHED
        locked.published_at = timezone.now()
        locked.save(update_fields=["status", "published_at", "updated_at"])
    return locked
