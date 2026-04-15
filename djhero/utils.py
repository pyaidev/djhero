import json
import math

from django.http import JsonResponse


def success_response(data=None, message="Success", status=200, **extra):
    """
    Standardized success JSON response.

    return success_response({"users": users_list})
    return success_response(data=None, message="Created", status=201)
    """
    payload = {"success": True, "message": message}
    if data is not None:
        payload["data"] = data
    payload.update(extra)
    return JsonResponse(payload, status=status)


def error_response(message="Error", status=400, errors=None, **extra):
    """
    Standardized error JSON response.
    

    return error_response("Not found", status=404)
    return error_response("Validation error", errors={"email": "Invalid format"})
    """
    payload = {"success": False, "error": message}
    if errors is not None:
        payload["errors"] = errors
    payload.update(extra)
    return JsonResponse(payload, status=status)


def paginated_response(queryset, page=1, per_page=20, serializer=None):
    """
    Return a paginated JSON response from a queryset.

    return paginated_response(User.objects.all(), page=1, per_page=10)
    return paginated_response(qs, page=2, serializer=lambda u: {"id": u.id, "name": u.name})
    """
    total = queryset.count()
    total_pages = math.ceil(total / per_page) if per_page > 0 else 0
    offset = (page - 1) * per_page
    items = queryset[offset:offset + per_page]

    if serializer:
        data = [serializer(item) for item in items]
    else:
        data = list(items.values()) if hasattr(items, "values") else list(items)

    return JsonResponse({
        "success": True,
        "data": data,
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
            "has_next": page < total_pages,
            "has_prev": page > 1,
        },
    })


def get_json_body(request, default=None):
    """
    Safely parse JSON body from a request.

    data = get_json_body(request)
    data = get_json_body(request, default={})
    """
    try:
        return json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return default


def get_client_ip(request):
    """
    Get the client's real IP address.

    ip = get_client_ip(request)
    """
    x_forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded:
        return x_forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")
