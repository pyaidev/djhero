import functools
import hashlib
import json
import logging
import time
import threading
import warnings

from django.core.cache import cache
from django.http import JsonResponse, HttpResponseNotAllowed, HttpResponseForbidden

from djhero.signals import (
    rate_limit_exceeded,
    auth_failed,
    view_timeout,
    view_exception,
    deprecated_view_accessed,
)

logger = logging.getLogger("djhero")


def cache_view(ttl=300, key_prefix="djhero"):
    """
    Cache the view response.

    @cache_view(ttl=300)
    def my_view(request):
        ...
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            cache_key = _build_cache_key(key_prefix, request)
            cached = cache.get(cache_key)
            if cached is not None:
                return cached
            response = view_func(request, *args, **kwargs)
            if hasattr(response, "status_code") and response.status_code == 200:
                cache.set(cache_key, response, ttl)
            return response

        return wrapper

    return decorator


def rate_limit(limit="100/h", key_func=None, message=None):
    """
    Apply rate limiting to a view.

    @rate_limit("100/h")       # 100 requests per hour
    @rate_limit("10/m")        # 10 requests per minute
    @rate_limit("1000/d")      # 1000 requests per day

    def my_view(request):
        ...
    """

    def decorator(view_func):
        max_requests, period = _parse_rate(limit)

        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if key_func:
                ident = key_func(request)
            else:
                ident = _get_client_ip(request)

            cache_key = f"djhero:rl:{view_func.__name__}:{ident}"
            request_count = cache.get(cache_key, 0)

            if request_count >= max_requests:
                rate_limit_exceeded.send(
                    sender=view_func, request=request, limit=limit, ip=ident
                )
                return JsonResponse(
                    {"error": message or "Rate limit exceeded. Try again later."},
                    status=429,
                )

            cache.set(cache_key, request_count + 1, period)
            response = view_func(request, *args, **kwargs)
            response["X-RateLimit-Limit"] = str(max_requests)
            response["X-RateLimit-Remaining"] = str(
                max(0, max_requests - request_count - 1)
            )
            return response

        return wrapper

    return decorator


def throttle(rate="1/s", key_func=None, message=None):
    """
    Enforce minimum interval between requests.

    @throttle("1/s")   # 1 request per second
    @throttle("5/m")   # 5 requests per minute
    """

    def decorator(view_func):
        max_requests, period = _parse_rate(rate)
        min_interval = period / max_requests

        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if key_func:
                ident = key_func(request)
            else:
                ident = _get_client_ip(request)

            cache_key = f"djhero:th:{view_func.__name__}:{ident}"
            last_request = cache.get(cache_key)
            now = time.time()

            if last_request and (now - last_request) < min_interval:
                return JsonResponse(
                    {"error": message or "Too many requests. Please slow down."},
                    status=429,
                )

            cache.set(cache_key, now, period)
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def auth_required(login_url=None, message=None):
    """
    Require authentication. Returns JSON 401 for AJAX, redirects otherwise.

    @auth_required()
    @auth_required(message="Please log in first")
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                auth_failed.send(
                    sender=view_func, request=request, reason="not_authenticated"
                )
                if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                    return JsonResponse(
                        {"error": message or "Authentication required."}, status=401
                    )
                from django.http import HttpResponseRedirect

                url = login_url or "/accounts/login/"
                return HttpResponseRedirect(f"{url}?next={request.path}")
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def permission_required(*perms, message=None):
    """
    Check that the user has the required permissions.

    @permission_required("app.can_edit", "app.can_delete")
    def my_view(request):
        ...
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return JsonResponse(
                    {"error": "Authentication required."}, status=401
                )
            if not request.user.has_perms(perms):
                return JsonResponse(
                    {"error": message or "Permission denied."}, status=403
                )
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def timeout(seconds=30, message=None):
    """
    Set a maximum execution time for a view.

    @timeout(seconds=5)
    def slow_view(request):
        ...
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            result = [None]
            exception = [None]

            def target():
                try:
                    result[0] = view_func(request, *args, **kwargs)
                except Exception as e:
                    exception[0] = e

            thread = threading.Thread(target=target)
            thread.start()
            thread.join(timeout=seconds)

            if thread.is_alive():
                view_timeout.send(
                    sender=view_func, request=request, seconds=seconds
                )
                return JsonResponse(
                    {"error": message or f"Request timed out after {seconds}s."},
                    status=504,
                )

            if exception[0]:
                raise exception[0]

            return result[0]

        return wrapper

    return decorator


def log_request(view_func=None, *, level=logging.INFO, log_body=False):
    """
    Log request details (method, path, status, duration, IP).

    @log_request
    @log_request(level=logging.DEBUG, log_body=True)
    """

    def decorator(func):
        @functools.wraps(func)
        def wrapper(request, *args, **kwargs):
            start = time.time()
            response = func(request, *args, **kwargs)
            duration = time.time() - start

            log_data = (
                f"{request.method} {request.path} "
                f"-> {response.status_code} ({duration:.3f}s) "
                f"[IP: {_get_client_ip(request)}]"
            )

            if log_body and request.body:
                log_data += f" Body: {request.body[:500]}"

            logger.log(level, log_data)
            response["X-Response-Time"] = f"{duration:.3f}s"
            return response

        return wrapper

    if view_func is not None:
        return decorator(view_func)
    return decorator


def ajax_required(view_func=None, *, message=None):
    """
    Accept only AJAX / JSON requests.

    @ajax_required
    def api_view(request):
        ...
    """

    def decorator(func):
        @functools.wraps(func)
        def wrapper(request, *args, **kwargs):
            is_ajax = (
                request.headers.get("X-Requested-With") == "XMLHttpRequest"
                or request.content_type == "application/json"
            )
            if not is_ajax:
                return JsonResponse(
                    {"error": message or "AJAX request required."}, status=400
                )
            return func(request, *args, **kwargs)

        return wrapper

    if view_func is not None:
        return decorator(view_func)
    return decorator


def method_required(*methods):
    """
    Restrict allowed HTTP methods.

    @method_required("GET", "POST")
    def my_view(request):
        ...
    """

    def decorator(view_func):
        allowed = [m.upper() for m in methods]

        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if request.method not in allowed:
                return HttpResponseNotAllowed(allowed)
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def json_response(view_func):
    """
    Automatically convert dict/list return values to JsonResponse.

    @json_response
    def my_view(request):
        return {"message": "hello"}       # -> JsonResponse
        return [1, 2, 3]                  # -> JsonResponse(safe=False)
        return {"data": "ok"}, 201        # -> JsonResponse with status 201
    """

    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        result = view_func(request, *args, **kwargs)
        if isinstance(result, tuple) and len(result) == 2:
            data, status = result
            if isinstance(data, dict):
                return JsonResponse(data, status=status)
            if isinstance(data, list):
                return JsonResponse(data, safe=False, status=status)
        if isinstance(result, dict):
            return JsonResponse(result)
        if isinstance(result, list):
            return JsonResponse(result, safe=False)
        return result

    return wrapper


def validate_json(*required_fields, methods=("POST", "PUT", "PATCH")):
    """
    Validate that the request body is valid JSON and contains required fields.

    @validate_json("name", "email")
    def create_user(request):
        data = json.loads(request.body)
        ...
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if request.method in methods:
                try:
                    data = json.loads(request.body)
                except (json.JSONDecodeError, ValueError):
                    return JsonResponse(
                        {"error": "Invalid JSON body."}, status=400
                    )
                missing = [f for f in required_fields if f not in data]
                if missing:
                    return JsonResponse(
                        {"error": f"Missing required fields: {', '.join(missing)}"},
                        status=400,
                    )
                request.json_data = data
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def require_fields(*fields, source="POST"):
    """
    Require specific fields in request data.

    @require_fields("username", "password", source="POST")
    @require_fields("q", source="GET")
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            data = getattr(request, source, {})
            missing = [f for f in fields if not data.get(f)]
            if missing:
                return JsonResponse(
                    {"error": f"Missing required fields: {', '.join(missing)}"},
                    status=400,
                )
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def handle_exceptions(view_func=None, *, log_errors=True, default_status=500):
    """
    Catch exceptions and return a proper JSON error response.

    @handle_exceptions
    @handle_exceptions(log_errors=True, default_status=500)
    def my_view(request):
        ...
    """

    def decorator(func):
        @functools.wraps(func)
        def wrapper(request, *args, **kwargs):
            try:
                return func(request, *args, **kwargs)
            except Exception as e:
                view_exception.send(
                    sender=func, request=request, exception=e
                )
                if log_errors:
                    logger.exception(f"Exception in {func.__name__}: {e}")
                return JsonResponse(
                    {"error": "Internal server error.", "detail": str(e)},
                    status=default_status,
                )

        return wrapper

    if view_func is not None:
        return decorator(view_func)
    return decorator


def staff_required(view_func=None, *, message=None):
    """
    Require that the user is a staff member.

    @staff_required
    def admin_view(request):
        ...
    """

    def decorator(func):
        @functools.wraps(func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return JsonResponse(
                    {"error": "Authentication required."}, status=401
                )
            if not request.user.is_staff:
                return JsonResponse(
                    {"error": message or "Staff access required."}, status=403
                )
            return func(request, *args, **kwargs)

        return wrapper

    if view_func is not None:
        return decorator(view_func)
    return decorator


def superuser_required(view_func=None, *, message=None):
    """
    Require that the user is a superuser.

    @superuser_required
    def super_admin_view(request):
        ...
    """

    def decorator(func):
        @functools.wraps(func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return JsonResponse(
                    {"error": "Authentication required."}, status=401
                )
            if not request.user.is_superuser:
                return JsonResponse(
                    {"error": message or "Superuser access required."}, status=403
                )
            return func(request, *args, **kwargs)

        return wrapper

    if view_func is not None:
        return decorator(view_func)
    return decorator


def cors(origins="*", methods=("GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"),
         headers=("Content-Type", "Authorization"), max_age=86400):
    """
    Add CORS headers to a view response.

    @cors()
    @cors(origins="https://example.com")
    @cors(origins=["https://a.com", "https://b.com"])
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if request.method == "OPTIONS":
                response = JsonResponse({}, status=204)
            else:
                response = view_func(request, *args, **kwargs)

            if isinstance(origins, (list, tuple)):
                origin = request.META.get("HTTP_ORIGIN", "")
                if origin in origins:
                    response["Access-Control-Allow-Origin"] = origin
            else:
                response["Access-Control-Allow-Origin"] = origins

            response["Access-Control-Allow-Methods"] = ", ".join(methods)
            response["Access-Control-Allow-Headers"] = ", ".join(headers)
            response["Access-Control-Max-Age"] = str(max_age)
            return response

        return wrapper

    return decorator


def paginate(per_page=20, max_per_page=100):
    """
    Add pagination parameters to request. Access via request.page and request.per_page.

    @paginate(per_page=20, max_per_page=100)
    def list_view(request):
        page = request.page          # current page number
        limit = request.per_page     # items per page
        offset = request.offset      # calculated offset
        ...
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            try:
                request.page = max(1, int(request.GET.get("page", 1)))
            except (ValueError, TypeError):
                request.page = 1
            try:
                request.per_page = min(
                    max_per_page, max(1, int(request.GET.get("per_page", per_page)))
                )
            except (ValueError, TypeError):
                request.per_page = per_page
            request.offset = (request.page - 1) * request.per_page
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def deprecated(message=None, sunset_date=None):
    """
    Mark a view as deprecated. Adds Deprecation and Sunset headers.

    @deprecated("Use /api/v2/users instead")
    @deprecated("Old endpoint", sunset_date="2025-06-01")
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            deprecated_view_accessed.send(
                sender=view_func, request=request, message=message
            )
            warnings.warn(
                f"{view_func.__name__} is deprecated. {message or ''}",
                DeprecationWarning,
                stacklevel=2,
            )
            response = view_func(request, *args, **kwargs)
            response["Deprecation"] = "true"
            if message:
                response["X-Deprecation-Notice"] = message
            if sunset_date:
                response["Sunset"] = sunset_date
            return response

        return wrapper

    return decorator


def retry_on_error(max_retries=3, delay=0.5, exceptions=(Exception,)):
    """
    Retry the view on specific exceptions.

    @retry_on_error(max_retries=3, delay=0.5)
    @retry_on_error(exceptions=(ConnectionError, TimeoutError))
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            last_exception = None
            for attempt in range(max_retries + 1):
                try:
                    return view_func(request, *args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt < max_retries:
                        logger.warning(
                            f"Retry {attempt + 1}/{max_retries} for "
                            f"{view_func.__name__}: {e}"
                        )
                        time.sleep(delay * (attempt + 1))
            logger.error(
                f"All {max_retries} retries failed for {view_func.__name__}"
            )
            return JsonResponse(
                {"error": "Service temporarily unavailable."},
                status=503,
            )

        return wrapper

    return decorator


def etag(etag_func=None):
    """
    Add ETag support for conditional GET requests.

    @etag(lambda req: hashlib.md5(str(req.GET).encode()).hexdigest())
    def my_view(request):
        ...
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if etag_func:
                tag = etag_func(request, *args, **kwargs)
                if_none_match = request.META.get("HTTP_IF_NONE_MATCH")
                if if_none_match and if_none_match == tag:
                    from django.http import HttpResponseNotModified
                    return HttpResponseNotModified()
                response = view_func(request, *args, **kwargs)
                response["ETag"] = tag
                return response
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def disable_csrf(view_func):
    """
    Disable CSRF protection for a view.

    @disable_csrf
    def webhook_view(request):
        ...
    """
    from django.views.decorators.csrf import csrf_exempt
    return csrf_exempt(view_func)


def cache_per_user(ttl=300):
    """
    Cache view response per authenticated user.

    @cache_per_user(ttl=120)
    def user_dashboard(request):
        ...
    """

    def decorator(view_func):
        @functools.wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return view_func(request, *args, **kwargs)

            user_id = request.user.pk
            path = request.get_full_path()
            cache_key = f"djhero:cpu:{view_func.__name__}:{user_id}:{hashlib.md5(path.encode()).hexdigest()}"

            cached = cache.get(cache_key)
            if cached is not None:
                return cached

            response = view_func(request, *args, **kwargs)
            if hasattr(response, "status_code") and response.status_code == 200:
                cache.set(cache_key, response, ttl)
            return response

        return wrapper

    return decorator


def query_debugger(view_func=None, *, log_queries=True, warn_threshold=10):
    """
    Log and count database queries executed during the view.
    Adds X-Query-Count and X-Query-Time headers.

    @query_debugger
    @query_debugger(warn_threshold=5)
    """

    def decorator(func):
        @functools.wraps(func)
        def wrapper(request, *args, **kwargs):
            from django.db import connection, reset_queries
            from django.conf import settings

            debug_was = settings.DEBUG
            settings.DEBUG = True
            reset_queries()

            response = func(request, *args, **kwargs)

            query_count = len(connection.queries)
            total_time = sum(float(q.get("time", 0)) for q in connection.queries)

            response["X-Query-Count"] = str(query_count)
            response["X-Query-Time"] = f"{total_time:.3f}s"

            if log_queries and query_count > 0:
                logger.debug(
                    f"{func.__name__}: {query_count} queries in {total_time:.3f}s"
                )

            if query_count > warn_threshold:
                logger.warning(
                    f"{func.__name__}: {query_count} queries exceeds "
                    f"threshold of {warn_threshold}"
                )

            settings.DEBUG = debug_was
            return response

        return wrapper

    if view_func is not None:
        return decorator(view_func)
    return decorator


# --- Helper functions ---


def _get_client_ip(request):
    x_forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded:
        return x_forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def _build_cache_key(prefix, request):
    path = request.get_full_path()
    raw = f"{prefix}:{request.method}:{path}"
    return hashlib.md5(raw.encode()).hexdigest()


def _parse_rate(rate_string):
    """
    "100/h" -> (100, 3600)
    "10/m"  -> (10, 60)
    "1000/d" -> (1000, 86400)
    "5/s"   -> (5, 1)
    """
    periods = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    count, unit = rate_string.split("/")
    if unit not in periods:
        raise ValueError(f"Invalid rate unit: {unit}. Use s, m, h, or d.")
    return int(count), periods[unit]
