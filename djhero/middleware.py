from django.core.cache import cache


class RateLimitMiddleware:
    """Middleware to support djhero's rate_limit decorator."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        return response
