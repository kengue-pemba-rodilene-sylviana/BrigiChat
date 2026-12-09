from datetime import timedelta
from functools import wraps

from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone


def rate_limit(cle_fn, max_appels, fenetre_sec):
    """Limitation de débit persistante en base, partagée entre workers Django."""
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
                return view(request, *args, **kwargs)
            from ChatBrigi.models import RateLimitEvent
            cle = f"rl:{cle_fn(request)}:{request.path}"[:255]
            cutoff = timezone.now() - timedelta(seconds=fenetre_sec)
            with transaction.atomic():
                RateLimitEvent.objects.filter(key=cle, created_at__lt=cutoff).delete()
                if RateLimitEvent.objects.filter(key=cle, created_at__gte=cutoff).count() >= max_appels:
                    return JsonResponse({"error": "Trop de requêtes, réessayez plus tard."}, status=429)
                RateLimitEvent.objects.create(key=cle)
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


def par_ip(request):
    # N'utilise pas X-Forwarded-For fourni par le client : REMOTE_ADDR est fiable sans proxy configuré.
    return request.META.get("REMOTE_ADDR", "")


def par_utilisateur(request):
    """Clé de débit propre à un compte, utile pour les heartbeats de présence."""
    user = getattr(request, "user", None)
    return f"{request.META.get('REMOTE_ADDR', '')}:{getattr(user, 'id', 'anonymous')}"
