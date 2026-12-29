from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_slug
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import filters, generics, mixins, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotAuthenticated, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticatedOrReadOnly
from rest_framework.response import Response

from articles import services
from articles.models import Article, Category
from articles.permissions import IsAuthorOrStaff
from articles.serializers import ArticleSerializer, CategorySerializer


class StableOrderingFilter(filters.OrderingFilter):
    """Adds the primary key, so that rows with equal values do not move between pages."""

    def get_ordering(self, request, queryset, view):
        ordering = super().get_ordering(request, queryset, view)
        return [*ordering, "-pk"] if ordering else ordering


class CategoryListView(generics.ListAPIView):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    permission_classes = [AllowAny]


@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter("category", str, description="Category slug"),
            OpenApiParameter("mine", bool, description="Your own articles, drafts included"),
        ]
    )
)
class ArticleViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    queryset = Article.objects.none()  # for the schema; see get_queryset
    serializer_class = ArticleSerializer
    permission_classes = [IsAuthenticatedOrReadOnly, IsAuthorOrStaff]
    lookup_field = "slug"
    lookup_value_regex = "[-a-zA-Z0-9_]+"
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    filter_backends = [filters.SearchFilter, StableOrderingFilter]
    search_fields = ["title", "body"]
    ordering_fields = ["published_at", "created_at", "title"]

    def get_queryset(self):
        articles = Article.objects.with_related()
        user = self.request.user
        if self.action != "list":
            return articles.visible_to(user)

        params = self.request.query_params
        if params.get("mine", "").lower() in {"1", "true"}:
            if not user.is_authenticated:
                raise NotAuthenticated()
            articles = articles.by_author(user)
        else:
            articles = articles.published()
        if category := params.get("category"):
            try:
                validate_slug(category)
            except DjangoValidationError as error:
                raise ValidationError({"category": error.messages}) from error
            articles = articles.in_category(category)
        return articles

    def perform_create(self, serializer) -> None:
        serializer.instance = services.create_article(
            author=self.request.user, **serializer.validated_data
        )

    def perform_update(self, serializer) -> None:
        serializer.instance = services.update_article(
            serializer.instance, serializer.validated_data
        )

    @extend_schema(request=None, responses=ArticleSerializer)
    @action(detail=True, methods=["post"])
    def publish(self, request, slug=None):
        article = services.publish_article(self.get_object())
        return Response(self.get_serializer(article).data)
