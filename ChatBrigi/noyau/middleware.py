
class SecurityHeadersMiddleware:
    """Ajoute une politique CSP et des en-têtes de sécurité communs."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        response.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "base-uri 'self'; "
            "object-src 'none'; "
            "frame-ancestors 'none'; "
            "img-src 'self' data: blob:; "
            "media-src 'self' blob:; "
            "font-src 'self' data: https://cdnjs.cloudflare.com https://fonts.gstatic.com; "
            "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
            "script-src 'self' 'unsafe-inline'; "
            "connect-src 'self'"
        )

        response.setdefault(
            "X-Content-Type-Options", "nosniff"
        )

        response.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )

        response.setdefault(
            "Permissions-Policy",
            "camera=(self), microphone=(self), geolocation=()"
        )

        return response
