import django.dispatch

# Fired when a rate limit is exceeded
rate_limit_exceeded = django.dispatch.Signal()

# Fired when authentication fails on a protected view
auth_failed = django.dispatch.Signal()

# Fired when a view times out
view_timeout = django.dispatch.Signal()

# Fired when a view raises an exception (caught by handle_exceptions)
view_exception = django.dispatch.Signal()

# Fired when a deprecated view is accessed
deprecated_view_accessed = django.dispatch.Signal()
