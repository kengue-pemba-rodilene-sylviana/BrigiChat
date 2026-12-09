// appel.js — WebRTC 1-à-1 (audio/vidéo) pour Brigi+ Chat
// Polling + signalisation via /appels/<id>/signal/{send,poll}/
(function () {
  "use strict";

  const CSRF = document.querySelector('[name=csrfmiddlewaretoken]')?.value
    || document.cookie.split('; ').find(c => c.startsWith('csrftoken='))?.split('=')[1];

  async function post(url, data = {}) {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "X-Requested-With": "XMLHttpRequest", "X-CSRFToken": CSRF },
      body: new URLSearchParams(data),
    });
    let payload = {};
    try { payload = await resp.json(); } catch (_) {}
    if (!resp.ok) throw new Error(payload.error || `Erreur ${resp.status}`);
    return payload;
  }

  async function getJson(url) {
    const resp = await fetch(url, { headers: { "X-Requested-With": "XMLHttpRequest" } });
    if (!resp.ok) throw new Error(`Erreur ${resp.status}`);
    return resp.json();
  }

  class Appel {
    constructor(opts) {
      this.convId = opts.convId;
      this.type = opts.type || "audio";
      this.appelId = opts.appelId || null;
      this.role = opts.role || "initiateur";
      this.pc = null;
      this.localStream = null;
      this.remoteStream = null;
      this.pollTimer = null;
      this.etatTimer = null;
      this.monPeerId = null;
      this.peerUsername = null;
      this.els = opts.els;
      this.autoAccept = !!opts.autoAccept;
      this._closing = false;
    }

    // ---------- Cycle de vie ----------

    async demarrer() {
      this._afficher(true);
      this.els.titre.textContent = this.type === "video" ? "Appel vidéo" : "Appel audio";
      if (this.type === "video") this._afficherVideo(true);

      // 1) Média local
      try {
        this.localStream = await navigator.mediaDevices.getUserMedia({
          audio: true,
          video: this.type === "video" ? { width: 640, height: 480 } : false,
        });
        this.els.videoLocal.srcObject = this.localStream;
      } catch (err) {
        this._erreur("Impossible d'accéder au micro/caméra : " + err.message);
        return;
      }

      // 2) Initier ou accepter
      if (this.role === "initiateur") {
        const r = await post(`/messages/${this.convId}/appel/initier/`, { type: this.type });
        this.appelId = r.appel_id;
        this.els.statut.textContent = "Sonnerie…";
        // Attendre que l'autre accepte (statut passe à "en_cours")
        this._attendreAcceptation();
      } else if (this.role === "recepteur" && this.autoAccept) {
        await post(`/appels/${this.appelId}/accepter/`);
        this.els.statut.textContent = "Connexion…";
        // Le destinataire attend l'offre de l'initiateur
        this._demarrerPollSignaux();
        this._demarrerEtatPoll();
      }

      // 3) Annoncer mon peer_id (utile pour identification)
      this.monPeerId = `peer_${this.appelId}_${Math.random().toString(36).slice(2, 10)}`;
      try {
        await post(`/appels/${this.appelId}/peer/`, { peer_id: this.monPeerId });
      } catch (_) {}
    }

    _attendreAcceptation() {
      this.etatTimer = setInterval(async () => {
        if (this._closing) return;
        try {
          const etat = await getJson(`/appels/${this.appelId}/etat/`);
          if (etat.statut === "en_cours") {
            clearInterval(this.etatTimer);
            await this._demarrerConnexion();
          } else if (["refuse", "manque", "termine", "annule", "echoue"].includes(etat.statut)) {
            clearInterval(this.etatTimer);
            this._fermer("Appel " + etat.statut);
          }
        } catch (_) {}
      }, 1000);
    }

    async _demarrerConnexion() {
      // Créer le PC
      this.pc = this._creerPC();

      // Trouver le username du destinataire
      try {
        const etat = await getJson(`/appels/${this.appelId}/etat/`);
        const moi = etat.participants.find(p => p.peer_id === this.monPeerId)?.username;
        const autre = etat.participants.find(p => p.username !== moi);
        this.peerUsername = autre?.username || null;
      } catch (_) {}

      if (!this.peerUsername) {
        this._erreur("Destinataire introuvable.");
        return;
      }

      // Créer l'offre
      const offre = await this.pc.createOffer();
      await this.pc.setLocalDescription(offre);

      // Envoyer l'offre
      await post(`/appels/${this.appelId}/signal/send/`, {
        destinataire: this.peerUsername,
        type: "offer",
        payload: JSON.stringify({ sdp: offre.sdp, type: offre.type }),
      });

      // Démarrer le polling des signaux (answer + ICE)
      this._demarrerPollSignaux();
      this._demarrerEtatPoll();
      this.els.statut.textContent = "Connexion…";
    }

    _creerPC() {
      const pc = new RTCPeerConnection({
        iceServers: [{ urls: "stun:stun.l.google.com:19302" }],
      });

      this.localStream.getTracks().forEach(track => pc.addTrack(track, this.localStream));

      pc.ontrack = (event) => {
        this.remoteStream = event.streams[0];
        this.els.videoDistant.srcObject = this.remoteStream;
        this._afficherVideo(true);
        this.els.statut.textContent = "En communication";
      };

      pc.onicecandidate = async (event) => {
        if (event.candidate && this.peerUsername) {
          try {
            await post(`/appels/${this.appelId}/signal/send/`, {
              destinataire: this.peerUsername,
              type: "ice",
              payload: JSON.stringify(event.candidate.toJSON()),
            });
          } catch (_) {}
        }
      };

      pc.onconnectionstatechange = () => {
        if (pc.connectionState === "failed" || pc.connectionState === "disconnected") {
          this._erreur("Connexion perdue.");
        }
      };

      return pc;
    }

    _demarrerPollSignaux() {
      this.pollTimer = setInterval(async () => {
        if (this._closing) return;
        try {
          const r = await post(`/appels/${this.appelId}/signal/poll/`);
          for (const s of (r.signaux || [])) {
            await this._traiterSignal(s);
          }
        } catch (_) {}
      }, 1500);
    }

    async _traiterSignal(s) {
      // Créer le PC si on est destinataire et qu'on reçoit une offre
      if (!this.pc && s.type === "offer") {
        this.pc = this._creerPC();
      }
      if (!this.pc) return;

      try {
        if (s.type === "offer") {
          const desc = typeof s.payload === "string" ? JSON.parse(s.payload) : s.payload;
          await this.pc.setRemoteDescription(new RTCSessionDescription(desc));
          const answer = await this.pc.createAnswer();
          await this.pc.setLocalDescription(answer);
          await post(`/appels/${this.appelId}/signal/send/`, {
            destinataire: s.expediteur,
            type: "answer",
            payload: JSON.stringify({ sdp: answer.sdp, type: answer.type }),
          });
          this.els.statut.textContent = "Connexion…";
        } else if (s.type === "answer") {
          const desc = typeof s.payload === "string" ? JSON.parse(s.payload) : s.payload;
          await this.pc.setRemoteDescription(new RTCSessionDescription(desc));
        } else if (s.type === "ice") {
          const cand = typeof s.payload === "string" ? JSON.parse(s.payload) : s.payload;
          try { await this.pc.addIceCandidate(new RTCIceCandidate(cand)); } catch (_) {}
        }
      } catch (err) {
        console.warn("Signal error:", err);
      }
    }

    _demarrerEtatPoll() {
      const interval = setInterval(async () => {
        if (this._closing) return;
        try {
          const r = await getJson(`/appels/${this.appelId}/etat/`);
          this._majDuree(r.duree);
          if (["refuse", "manque", "termine", "echoue", "annule"].includes(r.statut)) {
            clearInterval(interval);
            this._fermer("Appel terminé.");
          }
        } catch (_) {}
      }, 2000);
    }

    _majDuree(sec) {
      if (!this.els.duree) return;
      const m = Math.floor(sec / 60), s = sec % 60;
      this.els.duree.textContent = `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    }

    // ---------- Contrôles ----------

    async toggleMedia(champ) {
      try {
        const r = await post(`/appels/${this.appelId}/media/`, { champ });
        if (champ === "micro_coupe") {
          this.localStream.getAudioTracks().forEach(t => t.enabled = !r.micro_coupe);
        } else if (champ === "camera_coupee") {
          this.localStream.getVideoTracks().forEach(t => t.enabled = !r.camera_coupee);
        }
      } catch (err) { this._erreur(err.message); }
    }

    async raccrocher() {
      try { await post(`/appels/${this.appelId}/raccrocher/`); } catch (_) {}
      this._fermer("Appel terminé.");
    }

    async refuser() {
      try { await post(`/appels/${this.appelId}/refuser/`); } catch (_) {}
      this._fermer("Appel refusé.");
    }

    _afficher(oui) {
      this.els.overlay.style.display = oui ? "flex" : "none";
    }

    _afficherVideo(oui) {
      if (!this.els.videoBox) return;
      this.els.videoBox.style.display = oui ? "grid" : "none";
    }

    _erreur(msg) {
      if (this.els.statut) this.els.statut.textContent = msg;
      console.warn("[Appel]", msg);
    }

    _fermer(msg) {
      this._closing = true;
      if (this.pollTimer) clearInterval(this.pollTimer);
      if (this.etatTimer) clearInterval(this.etatTimer);
      if (this.pc) { try { this.pc.close(); } catch (_) {} this.pc = null; }
      if (this.localStream) {
        this.localStream.getTracks().forEach(t => t.stop());
        this.localStream = null;
      }
      this._afficher(false);
      if (msg && this.els.statut) this.els.statut.textContent = msg;
    }
  }

  window.BrigiAppel = Appel;
})();

(function () {
  "use strict";

  if (!document.body.classList.contains("auth-page")) return;

  const themeKey = "brigichat-theme";
  const button = document.getElementById("themeToggle");
  const icon = document.getElementById("themeIcon");
  if (!button || !icon) return;

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    const dark = theme === "dark";
    const label = dark ? "Activer le thème clair" : "Activer le thème sombre";
    button.setAttribute("aria-label", label);
    button.setAttribute("title", label);
    button.setAttribute("aria-pressed", String(dark));
    icon.innerHTML = dark
      ? '<i class="fas fa-sun" aria-hidden="true"></i>'
      : '<i class="fas fa-moon" aria-hidden="true"></i>';
  }

  let theme = "light";
  try {
    const savedTheme = localStorage.getItem(themeKey);
    if (savedTheme === "light" || savedTheme === "dark") theme = savedTheme;
  } catch (error) {
    console.error("Impossible de lire le thème enregistré.", error);
  }
  applyTheme(theme);

  button.addEventListener("click", function () {
    const nextTheme = document.documentElement.getAttribute("data-theme") === "dark"
      ? "light"
      : "dark";
    applyTheme(nextTheme);
    try {
      localStorage.setItem(themeKey, nextTheme);
    } catch (error) {
      console.error("Impossible d’enregistrer le thème choisi.", error);
    }
  });
})();