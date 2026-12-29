# Django Sample Project

[![CI](https://github.com/nguyenlongnhat238/django-sample-project/actions/workflows/ci.yml/badge.svg)](https://github.com/nguyenlongnhat238/django-sample-project/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A starting point for Django REST APIs: accounts with e-mail sign-in, a small articles domain, background tasks, with tests, Docker and CI already in place.

## Features

- **Accounts**: e-mail sign-in, activation and password reset by mail, JWT access and refresh tokens with rotation and revocation, Google and Facebook sign-in.
- **Articles**: drafts and publishing, categories, search, filtering, ordering and pagination.
- **Django REST framework** with an OpenAPI document and Swagger UI. **PostgreSQL**, **Redis** and **Celery** (worker and scheduler).
- **Safe defaults**: throttled authentication, sign-up, resend and reset answers that do not reveal who has an account, limits per client and per address, secure cookies and HSTS in production, no start without the required settings.
- **Docker**: one multi-stage Dockerfile, a development stack with live reload and a mail catcher, a production stack behind nginx with non-root users and read-only filesystems.
- **Quality**: pytest with a 90% coverage floor, Ruff, GitHub Actions, Dependabot.

## Quick start

You need Docker with Compose v2, and `make`.

```bash
git clone https://github.com/nguyenlongnhat238/django-sample-project.git
cd django-sample-project
make up     # build, start, apply the migrations
make seed   # optional sample data
```

| URL | What |
|---|---|
| <http://localhost:8000/api/docs> | Swagger UI |
| <http://localhost:8000/api/schema> | OpenAPI document |
| <http://localhost:8000/admin/> | Django admin |
| <http://localhost:8000/health/ready> | Readiness check |
| <http://localhost:8025> | Mailpit: every mail the app sends |

`make seed` creates `admin@example.com` and `author@example.com` and prints their password, which is new on every run. It only runs with the development and test settings.

## Commands

| Command | Does |
|---|---|
| `make up` / `make down` | Start or stop the stack |
| `make logs` | Follow the web and worker logs |
| `make test` | Tests with coverage |
| `make lint` / `make format` | Check or fix the style |
| `make migration` | Create migrations from the model changes |
| `make migrate` | Apply the migrations |
| `make shell` | Django shell |
| `make superuser` | Create an administrator |

The worker does not reload on change: run `docker compose restart worker` after editing a task.

## Structure

```text
app/
  manage.py
  config/        settings (base, dev, prod, test), urls, wsgi, asgi, celery
  core/          shared parts: timestamps, error format, pagination, health checks, logging
  users/         user model, sign-up and sign-in, social sign-in, mails, tasks
  articles/      categories, articles, the seed command
docker/          entrypoint, Gunicorn and nginx settings
requirements/    base.txt for production, dev.txt adds the tools
```

Every app keeps its tests in `tests/`. Views stay thin: they check permissions, validate the input and call a function in `services.py`, which owns the business rules and the transactions. Slow work goes to `tasks.py`, queued after the commit with ids as arguments.

## API

| Method | Path | Access |
|---|---|---|
| POST | `/api/v1/auth/register` | Public; always 201, the mail tells the rest |
| POST | `/api/v1/auth/activate` | `token` from the mail, plus `password` or `facebook_token` |
| POST | `/api/v1/auth/resend-activation` | Public |
| POST | `/api/v1/auth/login` | Public |
| POST | `/api/v1/auth/refresh` | Refresh token |
| POST | `/api/v1/auth/logout` | Refresh token |
| POST | `/api/v1/auth/password/forgot` | Public |
| POST | `/api/v1/auth/password/reset` | `token` from the mail, `new_password` |
| POST | `/api/v1/auth/password/change` | Signed in |
| POST | `/api/v1/auth/social/google` | Google `id_token` |
| POST | `/api/v1/auth/social/facebook` | Facebook `access_token` |
| GET, PATCH | `/api/v1/users/me` | Signed in |
| GET | `/api/v1/categories` | Public |
| GET | `/api/v1/articles?search=&category=&ordering=&page=&page_size=` | Public, published only |
| GET | `/api/v1/articles?mine=true` | Signed in, own drafts included |
| POST | `/api/v1/articles` | Signed in |
| GET | `/api/v1/articles/{slug}` | Public if published, else author or staff |
| PATCH, DELETE | `/api/v1/articles/{slug}` | Author or staff |
| POST | `/api/v1/articles/{slug}/publish` | Author or staff |

Categories are managed in the admin.

### Accounts

- **Sign-up**: `register` answers the same for every address. A new or unconfirmed one gets an activation mail, an active one a note that the account already exists, a disabled one nothing. An existing account is never changed.
- **Activation** needs the token from the mail **and** what was used to sign up: the password, or a fresh Facebook token of the same Facebook account. Nobody can get an account activated by sending somebody else the mail. A wrong proof does not use up the link.
- **Reset** also works for an account that was never activated. This is how the owner of an address takes over an account that somebody else created with it: the password and name are replaced and social links are removed. A disabled account stays disabled.
- **Mails**: at most one activation and one reset mail per address every `MAIL_COOLDOWN_SECONDS`, so a second request does not replace the link already sent. Mails to unconfirmed addresses carry no text chosen by the person who signed up.
- **Limits**: `AUTH_THROTTLE_RATE` per client, and `LOGIN_FAILURE_RATE` failed sign-ins per address. The second one means that somebody who knows an address can lock its sign-in for a while; a password reset lifts it. While Redis is down these endpoints answer 503.

```bash
ACCESS=$(curl -s localhost:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email": "author@example.com", "password": "<printed by make seed>"}' | jq -r .access)

curl localhost:8000/api/v1/articles \
  -H "Authorization: Bearer $ACCESS" -H 'Content-Type: application/json' \
  -d '{"title": "Hello", "body": "First article", "category": "guides"}'

curl -X POST localhost:8000/api/v1/articles/hello/publish -H "Authorization: Bearer $ACCESS"
```

Errors always have the same shape. `errors` is present only when fields are invalid.

```json
{"code": 400, "status": "Bad Request", "message": "...", "errors": {"title": ["..."]}}
```

### Social sign-in

Set `GOOGLE_CLIENT_ID`, or `FACEBOOK_APP_ID` and `FACEBOOK_APP_SECRET`. Without them the endpoint answers 503. The client obtains the token with the provider's own SDK and posts it; the server verifies it.

- Google accounts need a verified e-mail address.
- A known provider account signs in to the user it is linked to.
- An existing **active** account is linked only when Google is the authority for the address (`@gmail.com`, or a Workspace domain in the `hd` claim) and the user is not staff. Otherwise the answer is 409: sign in with the password, or reset it. Facebook never links to an existing account.
- A Google sign-in that meets a never activated account takes it over: the password and earlier links are removed and the account is activated.
- A new address creates an account. With Facebook, which does not vouch for the address, the answer is 202 and the account stays inactive until it is activated from the mail.

## Configuration

Development needs no configuration. For production, copy `.env.example` to `.env`.

| Variable | Default | Meaning |
|---|---|---|
| `SECRET_KEY` | required, 50+ characters | Signs tokens and sessions |
| `ALLOWED_HOSTS` | required | Host names, comma separated |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | required | Database account |
| `REDIS_PASSWORD` | required | Redis account |
| `ACTIVATION_URL`, `PASSWORD_RESET_URL` | required, `https` | Client pages that receive `?token=`. The activation page asks for the password, or signs in with Facebook again |
| `CSRF_TRUSTED_ORIGINS`, `CORS_ALLOWED_ORIGINS` | empty | Origins allowed to post forms, or to call the API from a browser |
| `HTTP_PORT` | `8080` | Port of nginx on the host |
| `TRUSTED_PROXIES` | `1` | Leave at 1: nginx works out the client address and passes only that one on |
| `SECURE_SSL_REDIRECT` | `true` | Redirect plain HTTP to HTTPS |
| `SECURE_HSTS_SECONDS`, `SECURE_HSTS_INCLUDE_SUBDOMAINS`, `SECURE_HSTS_PRELOAD` | one year, `false`, `false` | HSTS header. Turn the last two on only when every subdomain serves HTTPS |
| `WEB_CONCURRENCY` | `2` | Gunicorn workers |
| `AUTH_THROTTLE_RATE` | `10/min` | Limit per client on the authentication endpoints |
| `LOGIN_FAILURE_RATE` | `20/hour` | Failed sign-ins per address |
| `MAIL_COOLDOWN_SECONDS` | `60` | Time between two mails of a kind to one address |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | `localhost`, `587`, `true` | SMTP server |
| `DEFAULT_FROM_EMAIL` | `no-reply@example.com` | Sender |
| `GOOGLE_CLIENT_ID`, `FACEBOOK_APP_ID`, `FACEBOOK_APP_SECRET` | empty | Social sign-in |
| `LOG_LEVEL` | `INFO` | Logs are JSON lines on stdout |

With development settings the two mail URLs default to `http://localhost:3000/...`. Outside Compose the app also reads `DJANGO_SETTINGS_MODULE`, `POSTGRES_HOST`, `POSTGRES_PORT`, `REDIS_HOST`, `REDIS_PORT`, `TIME_ZONE`, `JWT_ACCESS_MINUTES`, `JWT_REFRESH_DAYS`, `ACTIVATION_TOKEN_HOURS`, `PASSWORD_RESET_TOKEN_MINUTES` and `UNACTIVATED_ACCOUNT_DAYS`. See [`app/config/settings`](app/config/settings).

## Production

```bash
cp .env.example .env    # set the secrets, hosts and SMTP server
docker compose -f compose.prod.yml up -d --build --wait
docker compose -f compose.prod.yml exec web python app/manage.py createsuperuser
```

nginx is the only published port and listens on `127.0.0.1`. It serves the static and media files and forwards the rest to Gunicorn.

- **TLS**: put a proxy that terminates TLS in front of nginx. It must send `X-Forwarded-Proto: https` and append the client address to `X-Forwarded-For`. To try the stack without TLS, send the first header yourself: `curl -H 'X-Forwarded-Proto: https' localhost:8080/api/v1/articles`.
- **Client address**: nginx believes `X-Forwarded-For` from the loopback and private networks only, reading from the right, so the limits follow the real client. A proxy with a public address needs its own `set_real_ip_from` line in `docker/nginx.conf`. `docker/smoke-client-address.sh` checks this against a running stack.
- **HSTS** is on for one year for the host itself. Subdomains and preload affect the whole domain and are off; the two matching Django checks (`security.W005`, `security.W021`) are silenced.
- **Migrations** and `collectstatic` run when `web` starts, and only there. With more than one `web` replica, move them to a release step.
- **Scheduler**: run exactly one `beat`. It deletes expired tokens and accounts that were never activated, once a day.
- **Backups**: keep copies of the `db_data` and `media_data` volumes.

## Add an app

```bash
docker compose exec web sh -c "mkdir app/projects && django-admin startapp projects app/projects"
```

1. Add it to `INSTALLED_APPS` in `app/config/settings/base.py`.
2. Inherit models from `core.models.TimeStampedModel`; put constraints and indexes in `Meta`.
3. Write the rules in `services.py`, raising `core.exceptions.ServiceError` or a subclass.
4. Add `serializers.py`, `views.py`, `urls.py`, and include the URLs in `app/config/urls.py`.
5. Add `tests/`, then run `make migration` and `make test`.

## Without Docker

You need Python 3.14, PostgreSQL and Redis.

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install -r requirements/dev.txt
export DJANGO_SETTINGS_MODULE=config.settings.dev POSTGRES_PASSWORD=<your database password>
python app/manage.py migrate
python app/manage.py runserver
pytest --cov
```

## License

[MIT](LICENSE)
