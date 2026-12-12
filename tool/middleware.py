"""Make each request's Vercel headers available to the Vercel SDK.

On Vercel, a function gets its short-lived OIDC token in the
x-vercel-oidc-token request header. The Sandbox SDK looks for it in a context
variable, which this middleware fills for the length of the request.
"""


class VercelRequestContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if "HTTP_X_VERCEL_OIDC_TOKEN" not in request.META:
            return self.get_response(request)
        from vercel.headers import headers_from_wsgi_environ, set_headers

        set_headers(headers_from_wsgi_environ(request.META))
        try:
            return self.get_response(request)
        finally:
            set_headers(None)
