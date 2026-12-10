"""Small helpers shared by the versioned JSON API."""

import json
from functools import wraps

from django.http import Http404, JsonResponse


def api_login_required(view_func):
    """Return a JSON 401 instead of redirecting an API client to the login page."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse(
                {'detail': 'Authentication credentials were not provided.'},
                status=401,
            )
        return view_func(request, *args, **kwargs)
    return wrapper


def api_roles_required(*roles):
    """Restrict an endpoint to the given account roles."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if getattr(request.user, 'role', None) not in roles and not request.user.is_superuser:
                return JsonResponse({'detail': 'You do not have permission to perform this action.'}, status=403)
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


def api_methods(*methods):
    """Use a consistent JSON 405 response for unsupported HTTP methods."""
    allowed = tuple(method.upper() for method in methods)

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if request.method not in allowed:
                return JsonResponse(
                    {'detail': 'Method not allowed.'},
                    status=405,
                    headers={'Allow': ', '.join(allowed)},
                )
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


def api_json_errors(view_func):
    """Keep Django's object-not-found responses JSON for API routes."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        try:
            return view_func(request, *args, **kwargs)
        except Http404:
            return JsonResponse({'detail': 'Resource not found.'}, status=404)
    return wrapper


def parse_json_body(request):
    """Parse an application/json request body or raise ValueError."""
    if request.content_type != 'application/json':
        raise ValueError('Content-Type must be application/json.')
    try:
        data = json.loads(request.body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError('Request body must contain valid JSON.')
    if not isinstance(data, dict):
        raise ValueError('Request body must be a JSON object.')
    return data


def form_errors(form):
    """Convert Django form validation errors to a stable JSON structure."""
    return {
        field: [error['message'] for error in errors]
        for field, errors in form.errors.get_json_data().items()
    }
