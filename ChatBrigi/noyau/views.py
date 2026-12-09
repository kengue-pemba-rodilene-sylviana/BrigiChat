# noyau/views.py
from django.shortcuts import render
from django.views.decorators.csrf import requires_csrf_token


@requires_csrf_token
def erreur_400(request, exception=None):
    """Requête malformée (CSRF invalide, JSON cassé, etc.)."""
    return render(request, "noyau/400.html", status=400)


@requires_csrf_token
def erreur_403(request, exception=None):
    """Accès refusé — utilisé rarement : préférer 404 pour ne pas révéler l'existence."""
    return render(request, "noyau/403.html", status=403)


def csrf_refuse(request, reason=""):
    return erreur_403(request)


def erreur_404(request, exception=None):
    """Ressource introuvable. Utilisée aussi pour /admin/ (SEC-01) et
    pour les accès non autorisés aux contenus d'autrui (SEC-12)."""
    return render(request, "noyau/404.html", status=404)


def erreur_500(request):
    """Erreur serveur. Aucune trace technique (SEC-17)."""
    return render(request, "noyau/500.html", status=500)