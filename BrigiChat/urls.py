from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from ChatBrigi import views as chat_views
from ChatBrigi.noyau import views

urlpatterns = [
    re_path(
        r"^(?:admin|django-admin)(?:/.*)?$",
        views.erreur_404,
        name="legacy_admin_not_found",
    ),
    path("", include("ChatBrigi.urls")),

    # ---------- Administration ----------
    path(f"{settings.BRIGI_ADMIN_PATH}/", chat_views.tableau_de_bord, name="admin_dashboard"),
    

    # Utilisateurs
    path(f"{settings.BRIGI_ADMIN_PATH}/utilisateurs/", chat_views.utilisateurs_liste, name="admin_utilisateurs"),
    path(f"{settings.BRIGI_ADMIN_PATH}/utilisateurs/<int:user_id>/", chat_views.utilisateur_detail, name="admin_utilisateur_detail"),
    path(f"{settings.BRIGI_ADMIN_PATH}/utilisateurs/<int:user_id>/bloquer/", chat_views.utilisateur_bloquer, name="admin_bloquer"),
    path(f"{settings.BRIGI_ADMIN_PATH}/utilisateurs/<int:user_id>/debloquer/", chat_views.utilisateur_debloquer, name="admin_debloquer"),
    path(f"{settings.BRIGI_ADMIN_PATH}/utilisateurs/<int:user_id>/desactiver/", chat_views.utilisateur_desactiver, name="admin_desactiver"),
    path(f"{settings.BRIGI_ADMIN_PATH}/utilisateurs/<int:user_id>/promouvoir/", chat_views.utilisateur_promouvoir, name="admin_promouvoir"),
    path(f"{settings.BRIGI_ADMIN_PATH}/utilisateurs/<int:user_id>/supprimer/", chat_views.utilisateur_supprimer, name="admin_supprimer_utilisateur"),

    # Signalements
    path(f"{settings.BRIGI_ADMIN_PATH}/signalements/", chat_views.signalements_liste, name="admin_signalements"),
    path(f"{settings.BRIGI_ADMIN_PATH}/signalements/<int:pk>/", chat_views.signalement_detail, name="admin_signalement_detail"),
    path(f"{settings.BRIGI_ADMIN_PATH}/signalements/<int:pk>/traiter/", chat_views.signalement_traiter, name="admin_signalement_traiter"),

    # Contenus (publication / commentaire)
    path(f"{settings.BRIGI_ADMIN_PATH}/publications/<int:pk>/supprimer/", chat_views.publication_supprimer, name="admin_pub_supprimer"),
    path(f"{settings.BRIGI_ADMIN_PATH}/commentaires/<int:pk>/supprimer/", chat_views.commentaire_supprimer_admin, name="admin_commentaire_supprimer"),

    # Reels
    path(f"{settings.BRIGI_ADMIN_PATH}/reels/", chat_views.reels_liste, name="admin_reels"),
    path(f"{settings.BRIGI_ADMIN_PATH}/reels/<int:pk>/supprimer/", chat_views.reel_supprimer_admin, name="admin_reel_supprimer"),
    path(f"{settings.BRIGI_ADMIN_PATH}/reels/<int:pk>/restaurer/", chat_views.reel_restaurer_admin, name="admin_reel_restaurer"),

    # Stories
    path(f"{settings.BRIGI_ADMIN_PATH}/stories/", chat_views.stories_liste, name="admin_stories"),
    path(f"{settings.BRIGI_ADMIN_PATH}/stories/<int:pk>/supprimer/", chat_views.story_supprimer_admin, name="admin_story_supprimer"),

    # Appels
    path(f"{settings.BRIGI_ADMIN_PATH}/appels/", chat_views.appels_liste, name="admin_appels"),
    path(f"{settings.BRIGI_ADMIN_PATH}/appels/<int:pk>/", chat_views.appel_detail, name="admin_appel_detail"),

    # Messages modérés
    path(f"{settings.BRIGI_ADMIN_PATH}/messages-signales/", chat_views.messages_signales_liste, name="admin_messages_signales"),
    path(f"{settings.BRIGI_ADMIN_PATH}/messages/<int:pk>/supprimer/", chat_views.message_supprimer_admin, name="admin_message_supprimer"),
    path(f"{settings.BRIGI_ADMIN_PATH}/messages/<int:pk>/restaurer/", chat_views.message_restaurer_admin, name="admin_message_restaurer"),

    # Corbeille
    path(f"{settings.BRIGI_ADMIN_PATH}/corbeille/", chat_views.corbeille, name="admin_corbeille"),
    path(f"{settings.BRIGI_ADMIN_PATH}/corbeille/publications/<int:pk>/restaurer/", chat_views.publication_restaurer, name="admin_pub_restaurer"),
    path(f"{settings.BRIGI_ADMIN_PATH}/corbeille/publications/<int:pk>/purger/", chat_views.publication_purger, name="admin_pub_purger"),
    path(f"{settings.BRIGI_ADMIN_PATH}/corbeille/commentaires/<int:pk>/restaurer/", chat_views.commentaire_restaurer, name="admin_commentaire_restaurer"),
    path(f"{settings.BRIGI_ADMIN_PATH}/corbeille/commentaires/<int:pk>/purger/", chat_views.commentaire_purger, name="admin_commentaire_purger"),

    # Statistiques / Recherche / Compteurs
    path(f"{settings.BRIGI_ADMIN_PATH}/statistiques/", chat_views.statistiques_detaillees, name="admin_statistiques"),
    path(f"{settings.BRIGI_ADMIN_PATH}/recherche/", chat_views.recherche_globale, name="admin_recherche"),
    path(f"{settings.BRIGI_ADMIN_PATH}/counts/", chat_views.admin_counts, name="admin_counts"),

    # Audit
    path(f"{settings.BRIGI_ADMIN_PATH}/audit/", chat_views.journal_audit, name="admin_audit"),

    # Exports
    path(f"{settings.BRIGI_ADMIN_PATH}/export/utilisateurs/", chat_views.export_utilisateurs, name="admin_export_users"),
    path(f"{settings.BRIGI_ADMIN_PATH}/export/publications/", chat_views.export_publications, name="admin_export_pubs"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

urlpatterns.append(
    re_path(r"^.*$", views.erreur_404, name="custom_not_found")
)

handler400 = "ChatBrigi.noyau.views.erreur_400"
handler403 = "ChatBrigi.noyau.views.erreur_403"
handler404 = "ChatBrigi.noyau.views.erreur_404"
handler500 = "ChatBrigi.noyau.views.erreur_500"