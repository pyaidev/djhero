import json
import time

from django.test import TestCase, RequestFactory
from django.http import JsonResponse
from django.contrib.auth.models import AnonymousUser, User

from djhero import (
    cache_view,
    cache_per_user,
    rate_limit,
    auth_required,
    permission_required,
    staff_required,
    superuser_required,
    log_request,
    ajax_required,
    method_required,
    timeout,
    throttle,
    json_response,
    validate_json,
    require_fields,
    handle_exceptions,
    cors,
    paginate,
    deprecated,
    retry_on_error,
    etag,
    disable_csrf,
    query_debugger,
)


class CacheViewTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_caches_response(self):
        call_count = 0

        @cache_view(ttl=10)
        def my_view(request):
            nonlocal call_count
            call_count += 1
            return JsonResponse({"count": call_count})

        request = self.factory.get("/test/")
        my_view(request)
        my_view(request)
        self.assertEqual(call_count, 1)

    def test_does_not_cache_non_200(self):
        call_count = 0

        @cache_view(ttl=10)
        def err_view(request):
            nonlocal call_count
            call_count += 1
            return JsonResponse({"error": "fail"}, status=500)

        request = self.factory.get("/test-err/")
        err_view(request)
        err_view(request)
        self.assertEqual(call_count, 2)


class CachePerUserTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_caches_per_user(self):
        call_count = 0

        @cache_per_user(ttl=10)
        def dashboard(request):
            nonlocal call_count
            call_count += 1
            return JsonResponse({"count": call_count})

        request = self.factory.get("/dash/")
        request.user = User(pk=1, username="testuser")
        dashboard(request)
        dashboard(request)
        self.assertEqual(call_count, 1)

    def test_no_cache_for_anonymous(self):
        call_count = 0

        @cache_per_user(ttl=10)
        def dashboard(request):
            nonlocal call_count
            call_count += 1
            return JsonResponse({"count": call_count})

        request = self.factory.get("/dash-anon/")
        request.user = AnonymousUser()
        dashboard(request)
        dashboard(request)
        self.assertEqual(call_count, 2)


class RateLimitTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_allows_within_limit(self):
        @rate_limit("5/m")
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        request.META["REMOTE_ADDR"] = "127.0.0.1"
        resp = my_view(request)
        self.assertEqual(resp.status_code, 200)

    def test_blocks_over_limit(self):
        @rate_limit("2/m")
        def limited_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        request.META["REMOTE_ADDR"] = "10.0.0.1"
        limited_view(request)
        limited_view(request)
        resp = limited_view(request)
        self.assertEqual(resp.status_code, 429)

    def test_rate_limit_headers(self):
        @rate_limit("10/h")
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        request.META["REMOTE_ADDR"] = "10.0.0.2"
        resp = my_view(request)
        self.assertEqual(resp["X-RateLimit-Limit"], "10")

    def test_custom_key_func(self):
        @rate_limit("2/m", key_func=lambda r: "global")
        def global_view(request):
            return JsonResponse({"ok": True})

        req1 = self.factory.get("/test/")
        req1.META["REMOTE_ADDR"] = "1.1.1.1"
        req2 = self.factory.get("/test/")
        req2.META["REMOTE_ADDR"] = "2.2.2.2"

        global_view(req1)
        global_view(req2)
        resp = global_view(req1)
        self.assertEqual(resp.status_code, 429)


class ThrottleTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_throttle_blocks_fast_requests(self):
        @throttle("1/s")
        def fast_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/throttle-test/")
        request.META["REMOTE_ADDR"] = "10.0.0.50"
        fast_view(request)
        resp = fast_view(request)
        self.assertEqual(resp.status_code, 429)


class AuthRequiredTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_rejects_anonymous_ajax(self):
        @auth_required()
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        request.user = AnonymousUser()
        resp = my_view(request)
        self.assertEqual(resp.status_code, 401)

    def test_redirects_anonymous_browser(self):
        @auth_required()
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        request.user = AnonymousUser()
        resp = my_view(request)
        self.assertEqual(resp.status_code, 302)

    def test_allows_authenticated(self):
        @auth_required()
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        request.user = User(username="test", pk=1)
        resp = my_view(request)
        self.assertEqual(resp.status_code, 200)

    def test_custom_login_url(self):
        @auth_required(login_url="/my-login/")
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/protected/")
        request.user = AnonymousUser()
        resp = my_view(request)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/my-login/", resp.url)


class StaffRequiredTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_rejects_non_staff(self):
        @staff_required
        def admin_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/admin/")
        request.user = User(username="regular", pk=2, is_staff=False)
        resp = admin_view(request)
        self.assertEqual(resp.status_code, 403)

    def test_allows_staff(self):
        @staff_required
        def admin_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/admin/")
        request.user = User(username="admin", pk=3, is_staff=True)
        resp = admin_view(request)
        self.assertEqual(resp.status_code, 200)

    def test_rejects_anonymous(self):
        @staff_required
        def admin_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/admin/")
        request.user = AnonymousUser()
        resp = admin_view(request)
        self.assertEqual(resp.status_code, 401)


class SuperuserRequiredTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_rejects_non_superuser(self):
        @superuser_required
        def super_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/super/")
        request.user = User(username="regular", pk=4, is_superuser=False)
        resp = super_view(request)
        self.assertEqual(resp.status_code, 403)

    def test_allows_superuser(self):
        @superuser_required
        def super_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/super/")
        request.user = User(username="super", pk=5, is_superuser=True)
        resp = super_view(request)
        self.assertEqual(resp.status_code, 200)


class LogRequestTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_adds_response_time_header(self):
        @log_request
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        resp = my_view(request)
        self.assertIn("X-Response-Time", resp)

    def test_with_params(self):
        @log_request(log_body=True)
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.post("/test/", data=b'{"key":"value"}', content_type="application/json")
        resp = my_view(request)
        self.assertIn("X-Response-Time", resp)


class AjaxRequiredTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_rejects_non_ajax(self):
        @ajax_required
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        resp = my_view(request)
        self.assertEqual(resp.status_code, 400)

    def test_allows_ajax(self):
        @ajax_required
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        resp = my_view(request)
        self.assertEqual(resp.status_code, 200)

    def test_allows_json_content_type(self):
        @ajax_required
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.post("/test/", content_type="application/json")
        resp = my_view(request)
        self.assertEqual(resp.status_code, 200)


class MethodRequiredTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_allows_correct_method(self):
        @method_required("GET")
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        resp = my_view(request)
        self.assertEqual(resp.status_code, 200)

    def test_rejects_wrong_method(self):
        @method_required("POST")
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        resp = my_view(request)
        self.assertEqual(resp.status_code, 405)

    def test_multiple_methods(self):
        @method_required("GET", "POST")
        def my_view(request):
            return JsonResponse({"ok": True})

        get_req = self.factory.get("/test/")
        post_req = self.factory.post("/test/")
        delete_req = self.factory.delete("/test/")

        self.assertEqual(my_view(get_req).status_code, 200)
        self.assertEqual(my_view(post_req).status_code, 200)
        self.assertEqual(my_view(delete_req).status_code, 405)


class TimeoutTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_returns_504_on_timeout(self):
        @timeout(seconds=1)
        def slow_view(request):
            time.sleep(3)
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        resp = slow_view(request)
        self.assertEqual(resp.status_code, 504)

    def test_allows_fast_view(self):
        @timeout(seconds=5)
        def fast_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        resp = fast_view(request)
        self.assertEqual(resp.status_code, 200)


class JsonResponseTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_dict_to_json(self):
        @json_response
        def my_view(request):
            return {"message": "hello"}

        request = self.factory.get("/test/")
        resp = my_view(request)
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["message"], "hello")

    def test_list_to_json(self):
        @json_response
        def my_view(request):
            return [1, 2, 3]

        request = self.factory.get("/test/")
        resp = my_view(request)
        data = json.loads(resp.content)
        self.assertEqual(data, [1, 2, 3])

    def test_dict_with_status(self):
        @json_response
        def my_view(request):
            return {"created": True}, 201

        request = self.factory.get("/test/")
        resp = my_view(request)
        self.assertEqual(resp.status_code, 201)

    def test_passthrough_response(self):
        @json_response
        def my_view(request):
            return JsonResponse({"already": True})

        request = self.factory.get("/test/")
        resp = my_view(request)
        self.assertEqual(resp.status_code, 200)


class ValidateJsonTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_valid_json(self):
        @validate_json("name", "email")
        def create(request):
            return JsonResponse({"ok": True})

        request = self.factory.post(
            "/test/",
            data=json.dumps({"name": "John", "email": "john@example.com"}),
            content_type="application/json",
        )
        resp = create(request)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(hasattr(request, "json_data"))

    def test_invalid_json(self):
        @validate_json("name")
        def create(request):
            return JsonResponse({"ok": True})

        request = self.factory.post(
            "/test/", data="not json", content_type="application/json"
        )
        resp = create(request)
        self.assertEqual(resp.status_code, 400)

    def test_missing_fields(self):
        @validate_json("name", "email")
        def create(request):
            return JsonResponse({"ok": True})

        request = self.factory.post(
            "/test/",
            data=json.dumps({"name": "John"}),
            content_type="application/json",
        )
        resp = create(request)
        self.assertEqual(resp.status_code, 400)
        data = json.loads(resp.content)
        self.assertIn("email", data["error"])

    def test_skips_get_requests(self):
        @validate_json("name")
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        resp = my_view(request)
        self.assertEqual(resp.status_code, 200)


class RequireFieldsTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_missing_get_fields(self):
        @require_fields("q", source="GET")
        def search(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/search/")
        resp = search(request)
        self.assertEqual(resp.status_code, 400)

    def test_present_get_fields(self):
        @require_fields("q", source="GET")
        def search(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/search/?q=hello")
        resp = search(request)
        self.assertEqual(resp.status_code, 200)


class HandleExceptionsTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_catches_exception(self):
        @handle_exceptions
        def bad_view(request):
            raise ValueError("Something broke")

        request = self.factory.get("/test/")
        resp = bad_view(request)
        self.assertEqual(resp.status_code, 500)
        data = json.loads(resp.content)
        self.assertIn("Something broke", data["detail"])

    def test_passes_normal_response(self):
        @handle_exceptions
        def good_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        resp = good_view(request)
        self.assertEqual(resp.status_code, 200)


class CorsTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_adds_cors_headers(self):
        @cors()
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        resp = my_view(request)
        self.assertEqual(resp["Access-Control-Allow-Origin"], "*")
        self.assertIn("GET", resp["Access-Control-Allow-Methods"])

    def test_specific_origins(self):
        @cors(origins=["https://example.com"])
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/", HTTP_ORIGIN="https://example.com")
        resp = my_view(request)
        self.assertEqual(resp["Access-Control-Allow-Origin"], "https://example.com")

    def test_options_preflight(self):
        @cors()
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.options("/test/")
        resp = my_view(request)
        self.assertEqual(resp.status_code, 204)


class PaginateTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_default_pagination(self):
        @paginate()
        def list_view(request):
            return JsonResponse({"page": request.page, "per_page": request.per_page})

        request = self.factory.get("/list/")
        resp = list_view(request)
        data = json.loads(resp.content)
        self.assertEqual(data["page"], 1)
        self.assertEqual(data["per_page"], 20)

    def test_custom_page(self):
        @paginate(per_page=10)
        def list_view(request):
            return JsonResponse({
                "page": request.page,
                "per_page": request.per_page,
                "offset": request.offset,
            })

        request = self.factory.get("/list/?page=3&per_page=5")
        resp = list_view(request)
        data = json.loads(resp.content)
        self.assertEqual(data["page"], 3)
        self.assertEqual(data["per_page"], 5)
        self.assertEqual(data["offset"], 10)

    def test_max_per_page(self):
        @paginate(per_page=10, max_per_page=50)
        def list_view(request):
            return JsonResponse({"per_page": request.per_page})

        request = self.factory.get("/list/?per_page=999")
        resp = list_view(request)
        data = json.loads(resp.content)
        self.assertEqual(data["per_page"], 50)


class DeprecatedTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_adds_deprecation_header(self):
        @deprecated("Use v2 API")
        def old_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        with self.assertWarns(DeprecationWarning):
            resp = old_view(request)
        self.assertEqual(resp["Deprecation"], "true")
        self.assertEqual(resp["X-Deprecation-Notice"], "Use v2 API")

    def test_sunset_header(self):
        @deprecated("Old", sunset_date="2025-12-31")
        def old_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        with self.assertWarns(DeprecationWarning):
            resp = old_view(request)
        self.assertEqual(resp["Sunset"], "2025-12-31")


class RetryOnErrorTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_retries_and_succeeds(self):
        attempt = 0

        @retry_on_error(max_retries=3, delay=0.01)
        def flaky_view(request):
            nonlocal attempt
            attempt += 1
            if attempt < 3:
                raise ConnectionError("Connection failed")
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        resp = flaky_view(request)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(attempt, 3)

    def test_returns_503_after_all_retries_fail(self):
        @retry_on_error(max_retries=2, delay=0.01)
        def always_fails(request):
            raise ConnectionError("Always fails")

        request = self.factory.get("/test/")
        resp = always_fails(request)
        self.assertEqual(resp.status_code, 503)


class EtagTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_adds_etag_header(self):
        @etag(lambda req: "abc123")
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        resp = my_view(request)
        self.assertEqual(resp["ETag"], "abc123")

    def test_returns_304_on_match(self):
        @etag(lambda req: "abc123")
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/", HTTP_IF_NONE_MATCH="abc123")
        resp = my_view(request)
        self.assertEqual(resp.status_code, 304)


class DisableCsrfTest(TestCase):
    def test_marks_csrf_exempt(self):
        @disable_csrf
        def webhook(request):
            return JsonResponse({"ok": True})

        self.assertTrue(getattr(webhook, "csrf_exempt", False))


class QueryDebuggerTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_adds_query_headers(self):
        @query_debugger
        def my_view(request):
            return JsonResponse({"ok": True})

        request = self.factory.get("/test/")
        resp = my_view(request)
        self.assertIn("X-Query-Count", resp)
        self.assertIn("X-Query-Time", resp)
