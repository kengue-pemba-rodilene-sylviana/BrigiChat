# noyau/decorateurs.py
import functools
from django.shortcuts import redirect, render
from django.http import JsonResponse
from ChatBrigi.models import Utilisateur


def _get_user(request):
    uid = request.session.get("user_id")
    if not uid:
        return None
    try:
        return Utilisateur.objects.get(pk=uid, is_active=True, is_blocked=False)
    except Utilisateur.DoesNotExist:
        request.session.flush()
        return None


def login_required(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        user = _get_user(request)
        if not user:
            if request.headers.get("x-requested-with") == "XMLHttpRequest":
                return JsonResponse({"error": "authentification_requise"}, status=401)
            return redirect("/connexion/")
        request.user = user
        return view(request, *args, **kwargs)
    return wrapper


def admin_required(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        user = _get_user(request)
        # SEC-03 : visiteur/client → 404, pas 403 (ne pas révéler l'existence)
        if not user or not user.is_admin or not request.session.get("admin_authenticated"):
            return render(request, "noyau/404.html", status=404)
        from django.utils import timezone
        from datetime import timedelta
        derniere = request.session.get("admin_last_activity")
        maintenant = timezone.now().timestamp()
        if not derniere or maintenant - float(derniere) > 30 * 60:
            request.session.flush()
            return render(request, "noyau/404.html", status=404)
        request.session["admin_last_activity"] = maintenant
        request.user = user
        return view(request, *args, **kwargs)
    return wrapper


def client_required(view):
    """Client uniquement (l'admin ne publie/like/commentе pas — section 2)."""
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        user = _get_user(request)
        if not user:
            return redirect("/connexion/")
        if not user.is_client:
            return render(request, "noyau/404.html", status=404)
        request.user = user
        return view(request, *args, **kwargs)
    return wrapper
