import json

from django.test import TestCase, RequestFactory

from djhero.utils import (
    success_response,
    error_response,
    get_json_body,
    get_client_ip,
)


class SuccessResponseTest(TestCase):
    def test_default(self):
        resp = success_response()
        data = json.loads(resp.content)
        self.assertTrue(data["success"])
        self.assertEqual(data["message"], "Success")
        self.assertEqual(resp.status_code, 200)

    def test_with_data(self):
        resp = success_response(data={"id": 1}, message="Created", status=201)
        data = json.loads(resp.content)
        self.assertTrue(data["success"])
        self.assertEqual(data["data"]["id"], 1)
        self.assertEqual(resp.status_code, 201)


class ErrorResponseTest(TestCase):
    def test_default(self):
        resp = error_response()
        data = json.loads(resp.content)
        self.assertFalse(data["success"])
        self.assertEqual(resp.status_code, 400)

    def test_with_errors(self):
        resp = error_response(
            "Validation failed",
            errors={"email": "Invalid"},
            status=422,
        )
        data = json.loads(resp.content)
        self.assertEqual(data["errors"]["email"], "Invalid")
        self.assertEqual(resp.status_code, 422)


class GetJsonBodyTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_valid_json(self):
        request = self.factory.post(
            "/test/",
            data=json.dumps({"key": "value"}),
            content_type="application/json",
        )
        data = get_json_body(request)
        self.assertEqual(data["key"], "value")

    def test_invalid_json(self):
        request = self.factory.post(
            "/test/", data="not json", content_type="text/plain"
        )
        data = get_json_body(request, default={})
        self.assertEqual(data, {})

    def test_default_none(self):
        request = self.factory.post(
            "/test/", data="bad", content_type="text/plain"
        )
        data = get_json_body(request)
        self.assertIsNone(data)


class GetClientIpTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_remote_addr(self):
        request = self.factory.get("/test/")
        request.META["REMOTE_ADDR"] = "192.168.1.1"
        self.assertEqual(get_client_ip(request), "192.168.1.1")

    def test_x_forwarded_for(self):
        request = self.factory.get(
            "/test/", HTTP_X_FORWARDED_FOR="10.0.0.1, 192.168.1.1"
        )
        self.assertEqual(get_client_ip(request), "10.0.0.1")
