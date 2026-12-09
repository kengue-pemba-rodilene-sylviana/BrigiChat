(function () {
  "use strict";

  const csrf = () => document.querySelector('[name="csrfmiddlewaretoken"]')?.value
    || document.cookie.split("; ").find(item => item.startsWith("csrftoken="))?.split("=")[1]
    || "";

  async function post(url, data) {
    const response = await fetch(url, {
      method: "POST",
      headers: { "X-CSRFToken": csrf(), "X-Requested-With": "XMLHttpRequest" },
      body: new URLSearchParams(data || {})
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `Erreur ${response.status}`);
    return result;
  }

  async function get(url) {
    const response = await fetch(url, { headers: { "X-Requested-With": "XMLHttpRequest" } });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `Erreur ${response.status}`);
    return result;
  }

  class Appel {
    constructor(options) {
      this.convId = options.convId;
      this.type = options.type || "audio";
      this.appelId = options.appelId || null;
      this.role = options.role || "initiateur";
      this.username = options.username;
      this.els = options.els;
      this.autoAccept = Boolean(options.autoAccept);
      this.onClose = options.onClose || (() => {});
      this.localStream = null;
      this.peerConnections = new Map();
      this.remoteElements = new Map();
      this.pendingCandidates = new Map();
      this.offersStarted = new Set();
      this.statusTimer = null;
      this.signalTimer = null;
      this.closed = false;
      this.monPeerId = null;
    }

    async demarrer() {
      this._show(true);
      this.els.titre.textContent = this.type === "video" ? "Appel vidéo" : "Appel audio";
      this._showVideo(this.type === "video");
      this.els.camera.style.display = this.type === "video" ? "inline-flex" : "none";
      this.els.statut.textContent = "Connexion au microphone…";

      try {
        this.localStream = await navigator.mediaDevices.getUserMedia({
          audio: true,
          video: this.type === "video" ? { width: 640, height: 480 } : false
        });
        this.els.videoLocal.srcObject = this.localStream;

        if (this.role === "initiateur") {
          const created = await post(`/messages/${this.convId}/appel/initier/`, { type: this.type });
          this.appelId = created.appel_id;
        }

        this.monPeerId = `peer_${this.appelId}_${Math.random().toString(36).slice(2, 10)}`;
        await post(`/appels/${this.appelId}/peer/`, { peer_id: this.monPeerId });

        if (this.role === "recepteur" && this.autoAccept) {
          await post(`/appels/${this.appelId}/accepter/`);
        }

        this.els.statut.textContent = this.role === "initiateur" ? "Sonnerie…" : "Connexion…";
        this._startPolling();
      } catch (error) {
        const message = error.message || "Impossible de démarrer l’appel.";
        this._setError(message);
        if (this.role === "recepteur" && this.appelId) {
          try { await post(`/appels/${this.appelId}/refuser/`); } catch (_) {}
        }
        this._stopLocalMedia();
        setTimeout(() => this._close(), 4000);
      }
    }

    _startPolling() {
      this._pollStatus();
      this._pollSignals();
      this.statusTimer = setInterval(() => this._pollStatus(), 1800);
      this.signalTimer = setInterval(() => this._pollSignals(), 900);
    }

    async _pollStatus() {
      if (this.closed || !this.appelId) return;
      try {
        const status = await get(`/appels/${this.appelId}/etat/`);
        if (this.els.duree) {
          const minutes = Math.floor(status.duree / 60);
          const seconds = status.duree % 60;
          this.els.duree.textContent = `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
        }
        if (["refuse", "manque", "termine", "echoue", "annule"].includes(status.statut)) {
          this._close("Appel terminé.");
          return;
        }
        if (status.statut === "en_cours") await this._connectPeers(status.participants);
      } catch (error) {
        this._setError(error.message);
      }
    }

    async _connectPeers(participants) {
      for (const participant of participants) {
        if (participant.username === this.username
            || participant.statut !== "connecte"
            || !participant.peer_id
            || this.username > participant.username
            || this.offersStarted.has(participant.username)) continue;
        await this._createOffer(participant.username);
      }
    }

    async _pollSignals() {
      if (this.closed || !this.appelId) return;
      try {
        const result = await post(`/appels/${this.appelId}/signal/poll/`);
        for (const signal of result.signaux || []) await this._handleSignal(signal);
      } catch (error) {
        this._setError(error.message);
      }
    }

    _createPeerConnection(username) {
      if (this.peerConnections.has(username)) return this.peerConnections.get(username);
      const connection = new RTCPeerConnection({
        iceServers: [{ urls: "stun:stun.l.google.com:19302" }]
      });
      this.localStream.getTracks().forEach(track => connection.addTrack(track, this.localStream));
      connection.ontrack = event => {
        const media = this._remoteElement(username);
        media.srcObject = event.streams[0];
        if (this.type === "video") this._showVideo(true);
        this.els.statut.textContent = "En communication";
      };
      connection.onicecandidate = event => {
        if (!event.candidate) return;
        post(`/appels/${this.appelId}/signal/send/`, {
          destinataire: username,
          type: "ice",
          payload: JSON.stringify(event.candidate.toJSON())
        }).catch(error => this._setError(error.message));
      };
      connection.onconnectionstatechange = () => {
        if (connection.connectionState === "failed") this._setError("La connexion a échoué. Vérifiez votre réseau.");
        if (connection.connectionState === "connected") this.els.statut.textContent = "En communication";
      };
      this.peerConnections.set(username, connection);
      return connection;
    }

    _remoteElement(username) {
      if (this.remoteElements.has(username)) return this.remoteElements.get(username);
      let media;
      if (this.type === "audio") {
        media = document.createElement("audio");
        media.autoplay = true;
        media.style.display = "none";
        this.els.overlay.appendChild(media);
      } else if (this.remoteElements.size === 0) {
        media = this.els.videoDistant;
      } else {
        media = document.createElement("video");
        media.autoplay = true;
        media.playsInline = true;
        this.els.videoBox.insertBefore(media, this.els.videoLocal);
      }
      this.remoteElements.set(username, media);
      return media;
    }

    async _createOffer(username) {
      if (this.closed || this.offersStarted.has(username)) return;
      this.offersStarted.add(username);
      try {
        const connection = this._createPeerConnection(username);
        const offer = await connection.createOffer();
        await connection.setLocalDescription(offer);
        await post(`/appels/${this.appelId}/signal/send/`, {
          destinataire: username,
          type: "offer",
          payload: JSON.stringify({ type: offer.type, sdp: offer.sdp })
        });
        this.els.statut.textContent = "Connexion…";
      } catch (error) {
        this.offersStarted.delete(username);
        this._setError(error.message);
      }
    }

    async _handleSignal(signal) {
      if (signal.type === "offer") {
        const connection = this._createPeerConnection(signal.expediteur);
        const offer = typeof signal.payload === "string" ? JSON.parse(signal.payload) : signal.payload;
        await connection.setRemoteDescription(new RTCSessionDescription(offer));
        await this._flushCandidates(signal.expediteur);
        const answer = await connection.createAnswer();
        await connection.setLocalDescription(answer);
        await post(`/appels/${this.appelId}/signal/send/`, {
          destinataire: signal.expediteur,
          type: "answer",
          payload: JSON.stringify({ type: answer.type, sdp: answer.sdp })
        });
        this.els.statut.textContent = "Connexion…";
        return;
      }

      const connection = this.peerConnections.get(signal.expediteur);
      if (signal.type === "answer" && connection) {
        const answer = typeof signal.payload === "string" ? JSON.parse(signal.payload) : signal.payload;
        await connection.setRemoteDescription(new RTCSessionDescription(answer));
        await this._flushCandidates(signal.expediteur);
      } else if (signal.type === "ice") {
        const candidate = typeof signal.payload === "string" ? JSON.parse(signal.payload) : signal.payload;
        if (!connection || !connection.remoteDescription) {
          const candidates = this.pendingCandidates.get(signal.expediteur) || [];
          candidates.push(candidate);
          this.pendingCandidates.set(signal.expediteur, candidates);
        } else {
          await connection.addIceCandidate(new RTCIceCandidate(candidate));
        }
      }
    }

    async _flushCandidates(username) {
      const connection = this.peerConnections.get(username);
      if (!connection?.remoteDescription) return;
      for (const candidate of this.pendingCandidates.get(username) || []) {
        await connection.addIceCandidate(new RTCIceCandidate(candidate));
      }
      this.pendingCandidates.delete(username);
    }

    async toggleMedia(field) {
      if (!this.appelId || !this.localStream) return;
      try {
        const result = await post(`/appels/${this.appelId}/media/`, { champ: field });
        const tracks = field === "micro_coupe"
          ? this.localStream.getAudioTracks()
          : this.localStream.getVideoTracks();
        const muted = field === "micro_coupe" ? result.micro_coupe : result.camera_coupee;
        tracks.forEach(track => { track.enabled = !muted; });
        const button = field === "micro_coupe" ? this.els.micro : this.els.camera;
        button?.classList.toggle("is-muted", muted);
      } catch (error) {
        this._setError(error.message);
      }
    }

    async raccrocher() {
      if (this.appelId) {
        try { await post(`/appels/${this.appelId}/raccrocher/`); } catch (error) { this._setError(error.message); }
      }
      this._close("Appel terminé.");
    }

    _stopLocalMedia() {
      if (this.localStream) {
        this.localStream.getTracks().forEach(track => track.stop());
        this.localStream = null;
      }
      if (this.els.videoLocal) this.els.videoLocal.srcObject = null;
    }

    _show(visible) {
      if (this.els.overlay) this.els.overlay.style.display = visible ? "flex" : "none";
    }

    _showVideo(visible) {
      if (this.els.videoBox) this.els.videoBox.style.display = visible ? "grid" : "none";
    }

    _setError(message) {
      if (this.els.statut) this.els.statut.textContent = message;
    }

    _close(message) {
      if (this.closed) return;
      this.closed = true;
      clearInterval(this.statusTimer);
      clearInterval(this.signalTimer);
      this.peerConnections.forEach(connection => connection.close());
      this.peerConnections.clear();
      this.remoteElements.forEach(media => {
        media.srcObject = null;
        if (media !== this.els.videoDistant) media.remove();
      });
      this.remoteElements.clear();
      this.pendingCandidates.clear();
      this.offersStarted.clear();
      this._stopLocalMedia();
      if (this.els.videoDistant) this.els.videoDistant.srcObject = null;
      this._show(false);
      if (message) this._setError(message);
      this.onClose();
    }
  }

  window.BrigiAppel = Appel;
})();
