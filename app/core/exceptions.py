"""Every error leaves the API with the same body:

{"code": 400, "status": "Bad Request", "message": "...", "errors": {...}}

`errors` is present only when fields are invalid.
"""

import logging
from http import HTTPStatus

from django.http import HttpRequest, JsonResponse
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler
from rest_framework.views import set_rollback

logger = logging.getLogger(__name__)


class ServiceError(exceptions.APIException):
    """A business rule was broken. Raise a subclass, or pass a message."""

    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "The request cannot be processed."


class Conflict(ServiceError):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with the current state."


class ServiceUnavailable(ServiceError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "The service is not available."


def error_body(code: int, message: str, errors: dict | None = None) -> dict:
    body = {"code": code, "status": HTTPStatus(code).phrase, "message": message}
    if errors:
        body["errors"] = errors
    return body


def exception_handler(exc: Exception, context: dict) -> Response:
    response = drf_exception_handler(exc, context)
    if response is None:
        logger.exception("Unhandled error", exc_info=exc)
        set_rollback()
        return Response(error_body(500, "Something went wrong."), status=500)

    errors = None
    if isinstance(exc, exceptions.ValidationError):
        message = "The request data is invalid."
        data = response.data
        errors = data if isinstance(data, dict) else {"non_field_errors": data}
    else:
        data = response.data
        detail = data.get("detail", data) if isinstance(data, dict) else data
        message = str(detail[0] if isinstance(detail, list) else detail)
    response.data = error_body(response.status_code, message, errors)
    return response


def _json_error(code: int, message: str) -> JsonResponse:
    return JsonResponse(error_body(code, message), status=code)


def bad_request(request: HttpRequest, exception: Exception) -> JsonResponse:
    return _json_error(400, "The request is not valid.")


def forbidden(request: HttpRequest, exception: Exception) -> JsonResponse:
    return _json_error(403, "You do not have permission to do this.")


def not_found(request: HttpRequest, exception: Exception) -> JsonResponse:
    return _json_error(404, "Not found.")


def server_error(request: HttpRequest) -> JsonResponse:
    return _json_error(500, "Something went wrong.")
