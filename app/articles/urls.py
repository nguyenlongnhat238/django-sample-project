from django.urls import path
from rest_framework.routers import SimpleRouter

from articles import views

router = SimpleRouter(trailing_slash=False)
router.register("articles", views.ArticleViewSet, basename="article")

urlpatterns = [
    path("categories", views.CategoryListView.as_view(), name="category-list"),
    *router.urls,
]
