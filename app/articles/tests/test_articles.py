from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.db import IntegrityError

from articles import services
from articles.models import Article, Category
from articles.tests.factories import ArticleFactory, CategoryFactory
from users.models import User
from users.tests.factories import UserFactory

ARTICLES = "/api/v1/articles"


def titles(response) -> list[str]:
    return [item["title"] for item in response.json()["results"]]


def test_public_sees_published_only(client, draft, published):
    assert titles(client.get(ARTICLES)) == ["Hello world"]
    assert client.get(f"{ARTICLES}/{published.slug}").status_code == 200
    assert client.get(f"{ARTICLES}/{draft.slug}").status_code == 404


def test_author_is_shown_without_address(client, published):
    author = client.get(f"{ARTICLES}/{published.slug}").json()["author"]
    assert author == {"id": published.author_id, "name": "User"}


def test_own_drafts(client, user, other_user, draft, published, sign_in):
    ArticleFactory(author=other_user, title="Not mine")
    assert client.get(f"{ARTICLES}?mine=true").status_code == 401
    sign_in(user)
    assert titles(client.get(ARTICLES)) == ["Hello world"]
    assert set(titles(client.get(f"{ARTICLES}?mine=true"))) == {"My draft", "Hello world"}
    assert client.get(f"{ARTICLES}/{draft.slug}").status_code == 200


def test_create_is_a_draft_of_the_caller(client, user, other_user, category, sign_in):
    data = {"title": "New one", "body": "Text", "category": "guides"}
    assert client.post(ARTICLES, data).status_code == 401
    sign_in(user)
    response = client.post(ARTICLES, data | {"status": "published", "author": other_user.pk})
    assert response.status_code == 201
    article = Article.objects.get()
    assert (article.author, article.status, article.slug) == (user, "draft", "new-one")


@pytest.mark.parametrize(
    ("field", "value"), [("title", "  "), ("body", ""), ("category", "missing")]
)
def test_create_validates(client, user, category, sign_in, field, value):
    sign_in(user)
    data = {"title": "T", "body": "B", "category": "guides"} | {field: value}
    response = client.post(ARTICLES, data)
    assert response.status_code == 400
    assert field in response.json()["errors"]


@pytest.mark.parametrize("title", ["Same title", "Xin chào", "漢字", "x" * 200])
def test_slugs_stay_unique(user, category, title):
    made = [
        services.create_article(author=user, title=title, body="b", category=category)
        for _ in range(2)
    ]
    assert made[0].slug != made[1].slug
    assert all(0 < len(article.slug) <= 220 for article in made)


def test_slug_attempts_are_limited(user, category, monkeypatch):
    monkeypatch.setattr(services.secrets, "token_hex", lambda size: "same")
    for slug in ("taken", "taken-same"):
        ArticleFactory(slug=slug)
    with pytest.raises(services.Conflict):
        services.create_article(author=user, title="Taken", body="b", category=category)


def test_other_integrity_errors_are_not_hidden(category, db):
    ghost = User(pk=None)
    with pytest.raises((IntegrityError, ValueError)):
        services.create_article(author=ghost, title="T", body="b", category=category)


def test_update_keeps_the_address(client, user, draft, sign_in):
    sign_in(user)
    response = client.patch(f"{ARTICLES}/{draft.slug}", {"title": "Changed"})
    assert response.status_code == 200
    assert (response.json()["title"], response.json()["slug"]) == ("Changed", draft.slug)
    assert client.put(f"{ARTICLES}/{draft.slug}", {}).status_code == 405


@pytest.mark.parametrize(
    ("method", "suffix"), [("patch", ""), ("delete", ""), ("post", "/publish")]
)
def test_other_users_cannot_change(client, other_user, draft, published, sign_in, method, suffix):
    sign_in(other_user)
    call = getattr(client, method)
    assert call(f"{ARTICLES}/{draft.slug}{suffix}").status_code == 404
    assert call(f"{ARTICLES}/{published.slug}{suffix}").status_code == 403
    client.credentials()
    assert call(f"{ARTICLES}/{published.slug}{suffix}").status_code == 401
    assert Article.objects.count() == 2


def test_staff_can_moderate(client, staff, draft, sign_in):
    sign_in(staff)
    assert client.delete(f"{ARTICLES}/{draft.slug}").status_code == 204


def test_publish_once(client, user, draft, sign_in):
    sign_in(user)
    first = client.post(f"{ARTICLES}/{draft.slug}/publish")
    assert first.status_code == 200
    assert first.json()["status"] == "published"
    second = client.post(f"{ARTICLES}/{draft.slug}/publish")
    assert second.json()["published_at"] == first.json()["published_at"]
    assert titles(client.get(ARTICLES)) == ["My draft"]


def test_database_keeps_status_and_date_together(draft):
    with pytest.raises(IntegrityError):
        Article.objects.filter(pk=draft.pk).update(status="published")


def test_search_filter_and_order(client, db):
    news = CategoryFactory(slug="news")
    ArticleFactory(title="Banana", body="yellow", category=news, published=True)
    ArticleFactory(title="Apple", body="green", published=True)
    assert titles(client.get(ARTICLES)) == ["Apple", "Banana"]
    assert titles(client.get(f"{ARTICLES}?search=yellow")) == ["Banana"]
    assert titles(client.get(f"{ARTICLES}?category=news")) == ["Banana"]
    assert titles(client.get(f"{ARTICLES}?category=none")) == []
    assert titles(client.get(f"{ARTICLES}?ordering=title")) == ["Apple", "Banana"]
    assert titles(client.get(f"{ARTICLES}?ordering=-title")) == ["Banana", "Apple"]


@pytest.mark.parametrize("count", [1, 10])
def test_list_queries_do_not_grow(client, db, django_assert_num_queries, count):
    ArticleFactory.create_batch(count, published=True)
    with django_assert_num_queries(2):  # the count and the page
        assert len(client.get(ARTICLES).json()["results"]) == count


def test_categories(client, category):
    assert client.get("/api/v1/categories").json()["results"] == [
        {"id": category.pk, "name": "Guides", "slug": "guides"}
    ]
    assert str(category) == "Guides"
    with pytest.raises(IntegrityError):
        CategoryFactory(name="GUIDES", slug="other")


def test_admin(client, staff, draft):
    client.force_login(staff)
    for path in ["category/", "category/add/", "article/", f"article/{draft.pk}/change/"]:
        assert client.get(f"/admin/articles/{path}").status_code == 200
    data = {"action": "publish", "_selected_action": [draft.pk]}
    client.post("/admin/articles/article/", data, format="multipart")
    draft.refresh_from_db()
    assert draft.status == "published"
    assert str(draft) == "My draft"


@pytest.mark.parametrize("debug", [True, False])
def test_seed(db, client, settings, debug):
    settings.DEBUG = debug
    UserFactory(email="author@example.com")
    for _ in range(2):
        output = StringIO()
        call_command("seed", stdout=output)
    assert User.objects.count() == 2
    assert (Category.objects.count(), Article.objects.published().count()) == (2, 2)

    printed = output.getvalue().strip().rsplit(" ", 1)[1]
    data = dict(email="admin@example.com", password=printed.strip())
    assert client.post("/api/v1/auth/login", data).status_code == 200


def test_seed_refuses_production(db, settings):
    settings.APP_ENV = "production"
    settings.DEBUG = True
    with pytest.raises(CommandError):
        call_command("seed")
    assert not User.objects.exists()


@pytest.mark.parametrize("query", ["category=%00", "category=a%00b", "category=a%20b"])
def test_category_filter_validates_the_slug(client, db, query):
    response = client.get(f"{ARTICLES}?{query}")
    assert response.status_code == 400
    assert response.json()["errors"]["category"]


@pytest.mark.parametrize(
    ("query", "code"),
    [("search=%00", 400), ("ordering=%00", 200), ("mine=%00", 200), ("page_size=%00", 200)],
)
def test_nul_in_other_parameters(client, published, query, code):
    assert client.get(f"{ARTICLES}?{query}").status_code == code


def test_nul_in_page_and_path(client, db):
    assert client.get(f"{ARTICLES}?page=%00").status_code == 404
    assert client.get(f"{ARTICLES}/a%00").status_code == 404


@pytest.mark.parametrize("value", ["a\x00", ["guides"], {"a": 1}, 5])
def test_category_in_the_body_is_validated(client, user, category, sign_in, value):
    sign_in(user)
    response = client.post(ARTICLES, {"title": "T", "body": "B", "category": value})
    assert response.status_code == 400
    assert response.json()["errors"]["category"]
