from django.core.exceptions import ValidationError
from django.core.validators import validate_slug
from rest_framework import serializers

from articles.models import Article, Category
from users.models import User


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name", "slug"]


class AuthorSerializer(serializers.ModelSerializer):
    """Public profile: never the e-mail address."""

    class Meta:
        model = User
        fields = ["id", "name"]


class CategorySlugField(serializers.SlugRelatedField):
    def to_internal_value(self, data):
        # Anything that is not a slug (a NUL byte, say) must not reach the database.
        try:
            validate_slug(data)
        except ValidationError, TypeError:
            self.fail("invalid")
        return super().to_internal_value(data)


class ArticleSerializer(serializers.ModelSerializer):
    author = AuthorSerializer(read_only=True)
    category = CategorySlugField(slug_field="slug", queryset=Category.objects.all())
    body = serializers.CharField(max_length=100_000)

    class Meta:
        model = Article
        fields = [
            "id",
            "slug",
            "title",
            "body",
            "category",
            "author",
            "status",
            "published_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "slug", "status", "published_at", "created_at", "updated_at"]
