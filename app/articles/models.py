from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from core.models import TimeStampedModel


class Category(TimeStampedModel):
    name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=90, unique=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name_plural = "categories"
        constraints = [
            models.UniqueConstraint(Lower("name"), name="articles_category_name_ci_unique"),
        ]

    def __str__(self) -> str:
        return self.name


class ArticleQuerySet(models.QuerySet):
    def with_related(self):
        return self.select_related("author", "category")

    def published(self):
        return self.filter(status=Article.Status.PUBLISHED)

    def by_author(self, user):
        return self.filter(author=user)

    def visible_to(self, user):
        """Published articles, plus the user's own drafts. Staff see everything."""
        if user.is_staff:
            return self
        condition = models.Q(status=Article.Status.PUBLISHED)
        if user.is_authenticated:
            condition |= models.Q(author=user)
        return self.filter(condition)

    def in_category(self, slug: str):
        return self.filter(category__slug=slug)


class Article(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="articles"
    )
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="articles")
    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True)
    body = models.TextField()
    status = models.CharField(max_length=10, choices=Status, default=Status.DRAFT)
    published_at = models.DateTimeField(null=True, blank=True)

    objects = ArticleQuerySet.as_manager()

    class Meta:
        ordering = ["-published_at", "-created_at", "-pk"]
        indexes = [
            models.Index(fields=["status", "-published_at"], name="articles_status_published_idx"),
            models.Index(fields=["author", "status"], name="articles_author_status_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status="draft", published_at__isnull=True)
                | models.Q(status="published", published_at__isnull=False),
                name="articles_status_matches_published_at",
            ),
        ]

    def __str__(self) -> str:
        return self.title
