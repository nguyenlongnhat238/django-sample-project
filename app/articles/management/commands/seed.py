import secrets

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from articles import services
from articles.models import Article, Category
from users.models import User

ACCOUNTS = [("admin@example.com", "Admin", True), ("author@example.com", "Author", False)]
CATEGORIES = [("News", "news"), ("Guides", "guides")]
ARTICLES = [
    ("Getting started", "guides", "How to run the project and call the API."),
    ("First release", "news", "The sample is ready."),
]


class Command(BaseCommand):
    help = "Create sample accounts and articles. Development and tests only."

    @transaction.atomic
    def handle(self, *args, **options):
        # DEBUG can be switched by anyone; APP_ENV is fixed by the settings module.
        if settings.APP_ENV not in {"development", "test"}:
            raise CommandError("seed only runs with development or test settings.")

        secret = secrets.token_urlsafe(12)
        users = {}
        for email, name, is_admin in ACCOUNTS:
            user = User.objects.filter(email=email).first() or User(email=email, name=name)
            user.is_staff = user.is_superuser = is_admin
            user.is_active = True
            user.set_password(secret)
            user.save()
            users[email] = user

        categories = {
            slug: Category.objects.get_or_create(slug=slug, defaults={"name": name})[0]
            for name, slug in CATEGORIES
        }
        for title, category, body in ARTICLES:
            if not Article.objects.filter(title=title).exists():
                article = services.create_article(
                    author=users["author@example.com"],
                    title=title,
                    body=body,
                    category=categories[category],
                )
                services.publish_article(article)

        self.stdout.write(f"Accounts: {', '.join(users)}")
        self.stdout.write(f"Password for both (new on every run): {secret}")
