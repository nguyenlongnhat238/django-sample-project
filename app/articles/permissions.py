from rest_framework.permissions import SAFE_METHODS, BasePermission


class IsAuthorOrStaff(BasePermission):
    """Anyone who can see the article may read it; only its author or staff may change it."""

    def has_object_permission(self, request, view, article) -> bool:
        if request.method in SAFE_METHODS:
            return True
        return request.user.is_staff or article.author_id == request.user.pk
