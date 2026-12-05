import logging
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse

logger = logging.getLogger(__name__)


def role_required(*roles: str, api: bool = False):
    allowed = frozenset(roles)

    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            user = request.user
            if not user.is_authenticated:
                if api:
                    return JsonResponse({"error": "Authentication required."}, status=401)
                return redirect_to_login(request.get_full_path())
            if user.role not in allowed:
                logger.warning(
                    "Access denied: user_id=%s role=%s path=%s required=%s",
                    user.pk, user.role, request.path, sorted(allowed),
                )
                if api:
                    return JsonResponse({"error": "You do not have permission to do this."}, status=403)
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapped

    return decorator
