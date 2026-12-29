from django.contrib import admin

from articles import services
from articles.models import Article, Category


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["name", "slug"]
    search_fields = ["name"]
    prepopulated_fields = {"slug": ["name"]}


@admin.register(Article)
class ArticleAdmin(admin.ModelAdmin):
    list_display = ["title", "author", "category", "status", "published_at"]
    list_filter = ["status", "category"]
    list_select_related = ["author", "category"]
    search_fields = ["title", "body"]
    autocomplete_fields = ["author", "category"]
    prepopulated_fields = {"slug": ["title"]}
    # Publishing goes through the service, which sets the date together with the status.
    readonly_fields = ["status", "published_at"]
    actions = ["publish"]

    @admin.action(description="Publish the selected articles", permissions=["change"])
    def publish(self, request, queryset):
        for article in queryset:
            services.publish_article(article)
