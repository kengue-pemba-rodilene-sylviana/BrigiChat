from django.urls import path
from ChatBrigi import views

urlpatterns = [
    path("inscription/", views.inscription, name="inscription"),
    path("connexion/", views.connexion, name="connexion"),
    path("deconnexion/", views.deconnexion, name="deconnexion"),

    path("mot-de-passe-oublie/",
         views.mot_de_passe_oublie,
         name="mot_de_passe_oublie"),

    path("reinitialiser/<str:token>/",
         views.reinitialiser_mdp,
         name="reinitialiser_mdp"),

    path("connexion/google/",
         views.google_login,
         name="google_login"),

    path("connexion/google/callback/",
         views.google_callback,
         name="google_callback"),

    path("profil/modifier/",
         views.profil_modifier,
         name="profil_modifier"),
    path("profil/photo/",
         views.profil_photo_modifier,
         name="profil_photo_modifier"),

    path("profil/<str:username>/",
         views.profil,
         name="profil"),

    path("", views.accueil_public, name="accueil_public"),
    path("presence/heartbeat/", views.presence_heartbeat, name="presence_heartbeat"),
    path("fil/", views.fil, name="fil"),
    path("recherche/", views.recherche_utilisateurs, name="recherche_utilisateurs"),

    path("publication/<int:pk>/", views.publication_detail, name="publication_detail"),
    path("publication/creer/",
         views.publication_creer,
         name="publication_creer"),
    path("publication/<int:pk>/modifier/", views.publication_modifier, name="publication_modifier"),
    path("publication/<int:pk>/supprimer/", views.publication_supprimer_auteur, name="publication_supprimer_auteur"),
    path("publication/<int:pk>/image/<int:image_id>/telecharger/", views.image_telecharger, name="image_telecharger"),
    path("commentaire/<int:pk>/supprimer/", views.commentaire_supprimer, name="commentaire_supprimer"),

    path("publication/<int:pk>/like/",
         views.publication_liker,
         name="publication_liker"),
    path("publication/<int:pk>/partager/",
         views.publication_partager,
         name="publication_partager"),

    path("publication/<int:pk>/commenter/",
         views.commentaire_creer,
         name="commentaire_creer"),

    path("commentaire/<int:pk>/reponses/",
         views.commentaires_enfants,
         name="commentaires_enfants"),

    path("abonner/<str:username>/",
         views.abonner,
         name="abonner"),

    path("desabonner/<str:username>/",
         views.desabonner,
         name="desabonner"),

    path("stories/actives/",
         views.stories_actives,
         name="stories_actives"),
    path("stories/<int:pk>/voir/", views.story_marquer_vue, name="story_marquer_vue"),
    path("stories/<int:pk>/repondre/", views.story_repondre, name="story_repondre"),

    path("stories/creer/",
         views.story_creer,
         name="story_creer"),

    path("signaler/",
         views.signaler,
         name="signaler"),

    path("notifications/",
         views.centre,
         name="notifications_centre"),

    path("notifications/count/",
         views.non_lues_count,
         name="notifications_count"),

    path("notifications/<int:pk>/lu/",
         views.marquer_lu,
         name="notifications_lu"),
    path("notifications/<int:pk>/amitie/accepter/",
         views.demande_amitie_accepter,
         name="demande_amitie_accepter"),
    path("notifications/<int:pk>/amitie/refuser/",
         views.demande_amitie_refuser,
         name="demande_amitie_refuser"),

    path("notifications/<int:pk>/supprimer/",
         views.notification_supprimer,
         name="notification_supprimer"),

    path("reels/nouveaux/count/",
         views.reels_nouveaux_count,
         name="reels_count"),

    path("notifications/tout-lu/",
         views.tout_marquer_lu,
         name="notifications_tout_lu"),

    path("messages/count/", views.messages_non_lus_count, name="messages_count"),
    path("messages/non-lus/", views.conversations_non_lus, name="conversations_non_lus"),
    path("messages/<int:conv_id>/recents/", views.conversation_messages_recents, name="conversation_messages_recents"),
    path("messages/",
         views.conversations_liste,
         name="conversations_liste"),

    path("messages/<int:conv_id>/actions/",
         views.conversation_action,
         name="conversation_action"),
    path("messages/<int:conv_id>/<int:message_id>/actions/",
         views.message_action,
         name="message_action"),

    path("messages/<int:conv_id>/",
         views.conversation_detail,
         name="conversation_detail"),

    path("messages/<int:conv_id>/fond/",
         views.conversation_fond_modifier,
         name="conversation_fond_modifier"),

    path("messages/<int:conv_id>/fond/image/",
         views.conversation_fond_image,
         name="conversation_fond_image"),

    path("messages/creer/",
         views.conversation_creer_privee,
         name="conversation_creer_privee"),

    path("messages/<int:conv_id>/envoyer/",
         views.message_envoyer,
         name="message_envoyer"),

    path("messages/<int:conv_id>/<int:message_id>/modifier/",
         views.message_modifier,
         name="message_modifier"),

    path("messages/<int:conv_id>/<int:message_id>/transferer/",
         views.message_transfere,
         name="message_transfere"),

    path("messages/<int:conv_id>/lu/",
         views.conversation_marquer_lu,
         name="conversation_marquer_lu"),

    path("messages/<int:conv_id>/vocal/",
         views.vocal_envoyer,
         name="vocal_envoyer"),

    path("messages/piece-jointe/<int:piece_id>/",
         views.message_piece_jointe,
         name="message_piece_jointe"),

    path("messages/vocal/<int:vocal_id>/",
         views.vocal_stream,
         name="vocal_stream"),

    path("messages/vocal/<int:vocal_id>/ecoute/",
         views.vocal_marquer_ecoute,
         name="vocal_marquer_ecoute"),
    
    path("amis/",
         views.amis,
         name="amis"),
    path("profil/<str:username>/amis/", views.relations_utilisateur, {"type_relation": "amis"}, name="profil_amis"),
    path("profil/<str:username>/abonnes/", views.relations_utilisateur, {"type_relation": "abonnes"}, name="profil_abonnes"),
    path("profil/<str:username>/abonnements/", views.relations_utilisateur, {"type_relation": "abonnements"}, name="profil_abonnements"),

    path("reels/",
         views.reels,
         name="reels"),
    
        path("reels/creer/",
         views.reel_creer,
         name="reel_creer"),

    path("reels/<int:pk>/like/",
         views.reel_liker,
         name="reel_liker"),

    path("reels/<int:pk>/commenter/",
         views.reel_commenter,
         name="reel_commenter"),
    path("reels/commentaire/<int:pk>/supprimer/",
         views.reel_commentaire_supprimer,
         name="reel_commentaire_supprimer"),
    
     
     # Appels (client)
     path("bloquer/<str:username>/", views.bloquer_utilisateur, name="bloquer_utilisateur"),
     path("debloquer/<str:username>/", views.debloquer_utilisateur, name="debloquer_utilisateur"),
     path("blocages/", views.blocages_liste, name="blocages_liste"),
     path("appels/etat/en-attente/", views.appel_en_attente, name="appel_en_attente"),
     path("messages/<int:conv_id>/appel/initier/", views.appel_initier, name="appel_initier"),
     path("appels/<int:appel_id>/etat/", views.appel_etat, name="appel_etat"),
     path("appels/<int:appel_id>/accepter/", views.appel_accepter, name="appel_accepter"),
     path("appels/<int:appel_id>/refuser/", views.appel_refuser, name="appel_refuser"),
     path("appels/<int:appel_id>/raccrocher/", views.appel_raccrocher, name="appel_raccrocher"),
     path("appels/<int:appel_id>/media/", views.appel_toggle_media, name="appel_toggle_media"),
     path("appels/<int:appel_id>/peer/", views.appel_set_peer, name="appel_set_peer"),
     path("appels/<int:appel_id>/signal/send/", views.appel_signal_send, name="appel_signal_send"),
     path("appels/<int:appel_id>/signal/poll/", views.appel_signal_poll, name="appel_signal_poll"),
     path("messages/groupe/creer/", views.conversation_creer_groupe, name="conversation_creer_groupe"),
     path("messages/<int:conv_id>/groupe/ajouter/", views.groupe_ajouter_participant, name="groupe_ajouter"),
     path("messages/<int:conv_id>/groupe/retirer/<str:username>/", views.groupe_retirer_participant, name="groupe_retirer"),
     path("messages/<int:conv_id>/groupe/quitter/", views.groupe_quitter, name="groupe_quitter"),
     
     path("parametres/", views.parametres, name="parametres"),
     path("parametres/mot-de-passe/", views.changer_mot_de_passe, name="changer_mot_de_passe"),
     path("parametres/sessions/", views.mes_sessions, name="mes_sessions"),
     path("parametres/sessions/<str:session_key>/deconnecter/", views.deconnecter_session, name="deconnecter_session"),
     path("parametres/supprimer-compte/", views.supprimer_compte, name="supprimer_compte"),
     
     # --- Blocage utilisateur ---
     path("bloquer/<str:username>/", views.bloquer_utilisateur, name="bloquer_utilisateur"),
     path("debloquer/<str:username>/", views.debloquer_utilisateur, name="debloquer_utilisateur"),

     # --- Groupes ---
     path("messages/<int:conv_id>/groupe/ajouter/", views.groupe_ajouter_participant, name="groupe_ajouter"),
     path("messages/<int:conv_id>/groupe/retirer/<str:username>/", views.groupe_retirer_participant, name="groupe_retirer"),
     path("messages/<int:conv_id>/groupe/quitter/", views.groupe_quitter, name="groupe_quitter"),

     # --- Paramètres / sécurité ---
     path("parametres/sessions/<str:session_key>/deconnecter/", views.deconnecter_session, name="deconnecter_session"),

     # --- Appels audio/vidéo (client) ---
     path("messages/<int:conv_id>/appel/initier/", views.appel_initier, name="appel_initier"),
     path("appels/<int:appel_id>/etat/", views.appel_etat, name="appel_etat"),
     path("appels/<int:appel_id>/accepter/", views.appel_accepter, name="appel_accepter"),
     path("appels/<int:appel_id>/refuser/", views.appel_refuser, name="appel_refuser"),
     path("appels/<int:appel_id>/raccrocher/", views.appel_raccrocher, name="appel_raccrocher"),
     path("appels/<int:appel_id>/media/", views.appel_toggle_media, name="appel_toggle_media"),
     path("appels/<int:appel_id>/peer/", views.appel_set_peer, name="appel_set_peer"),
     path("appels/<int:appel_id>/signal/send/", views.appel_signal_send, name="appel_signal_send"),
     path("appels/<int:appel_id>/signal/poll/", views.appel_signal_poll, name="appel_signal_poll"),
]