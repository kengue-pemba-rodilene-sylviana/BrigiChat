(function () {
  "use strict";

  const main = document.getElementById("conversationMain");
  const list = document.getElementById("conversationList");
  const overlay = document.getElementById("appelOverlay");
  const root = document.querySelector(".messagerie-page");
  if (!main || !list || !root) return;

  let activeCall = null;
  let recorder = null;
  let recorderStream = null;
  let recorderChunks = [];
  let recorderStartedAt = 0;
  let recordingTimer = null;
  let selectedAttachments = [];
  let pendingReply = null;
  let editingMessageId = null;
  let draftBeforeEdit = "";
  let forwardMessageId = null;
  let modifiedAfterCursor = null;
  let backgroundPreviewUrl = null;
  let conversationPressTimer = null;
  let messagePressTimer = null;
  let conversationPressStart = null;
  let messagePressStart = null;
  let suppressConversationClick = null;
  let suppressMessageClick = null;
  let contextMenuConversation = null;

  function csrfToken(form) {
    return form?.querySelector('[name="csrfmiddlewaretoken"]')?.value
      || document.querySelector("#messagerie-action-csrf [name='csrfmiddlewaretoken']")?.value
      || document.cookie.split("; ").find(item => item.startsWith("csrftoken="))?.split("=")[1]
      || "";
  }

  async function loadConversation(url, updateHistory) {
    closeContextMenu();
    try {
      const response = await fetch(url, {
        headers: { "X-Requested-With": "XMLHttpRequest" }
      });
      if (!response.ok) throw new Error("Impossible d’ouvrir cette conversation.");
      clearAttachments();
      cancelEditing(false);
      clearReply();
      const forwardDialog = document.getElementById("message-forward-dialog");
      if (forwardDialog?.open) forwardDialog.close();
      closeConversationMenu();
      const backgroundDialog = document.getElementById("conversation-background-dialog");
      if (backgroundDialog?.open) backgroundDialog.close();
      clearBackgroundPreview();
      forwardMessageId = null;
      main.innerHTML = await response.text();
      initializeMessageActions(main);
      modifiedAfterCursor = getPanel()?.dataset.modifiedCursor || null;
      applyConversationBackground(getPanel());
      list.querySelectorAll(".conversation-item").forEach(item => {
        item.classList.toggle("active", item.href === new URL(url, location.href).href);
      });
      if (updateHistory) history.pushState({ conversation: true }, "", url);
      markRead();
      pollMessages();
    } catch (error) {
      main.textContent = error.message;
    }
  }

  list.addEventListener("click", event => {
    const item = event.target.closest("a.conversation-item");
    if (item && suppressConversationClick === item) {
      suppressConversationClick = null;
      event.preventDefault();
      return;
    }
    if (!item || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    loadConversation(item.href, true);
  });

  list.addEventListener("pointerdown", event => {
    const item = event.target.closest("a.conversation-item");
    if (!item || event.button !== 0 || event.target.closest("button")) return;
    window.clearTimeout(conversationPressTimer);
    conversationPressStart = { x: event.clientX, y: event.clientY };
    conversationPressTimer = window.setTimeout(() => {
      setClickSuppression("conversation", item);
      showConversationActions(item, event.clientX, event.clientY);
    }, 550);
  });
  ["pointerup", "pointercancel", "pointerleave"].forEach(type => {
    list.addEventListener(type, () => {
      window.clearTimeout(conversationPressTimer);
      conversationPressStart = null;
    });
  });
  list.addEventListener("pointermove", event => {
    if (conversationPressStart
      && Math.hypot(event.clientX - conversationPressStart.x, event.clientY - conversationPressStart.y) > 12) {
      window.clearTimeout(conversationPressTimer);
      conversationPressStart = null;
    }
  });
  list.addEventListener("contextmenu", event => {
    const item = event.target.closest("a.conversation-item");
    if (!item) return;
    event.preventDefault();
    setClickSuppression("conversation", item);
    showConversationActions(item, event.clientX, event.clientY);
  });

  window.addEventListener("popstate", () => {
    const match = location.pathname.match(/^\/messages\/(\d+)\/?$/);
    if (match) loadConversation(location.pathname + location.search, false);
    else location.reload();
  });

  function getPanel() {
    return document.getElementById("conversation-page");
  }

  function applyConversationBackground(panel, preset, imageUrl) {
    const thread = panel?.querySelector("#conversation-thread");
    if (!thread) return;
    const supportedPresets = ["classique", "ocean", "coucher_soleil", "lavande", "foret"];
    const selectedPreset = preset || panel.dataset.backgroundPreset || "classique";
    thread.dataset.backgroundPreset = supportedPresets.includes(selectedPreset) ? selectedPreset : "classique";
    const source = imageUrl === undefined ? panel.dataset.backgroundImage : imageUrl;
    if (!source) {
      thread.classList.remove("has-custom-background");
      thread.style.backgroundImage = "";
      thread.style.backgroundSize = "";
      thread.style.backgroundPosition = "";
      return;
    }
    const safeUrl = new URL(source, window.location.href);
    if (safeUrl.origin !== window.location.origin) return;
    thread.classList.add("has-custom-background");
    thread.style.backgroundImage =
      `linear-gradient(rgba(255,255,255,.52),rgba(255,255,255,.58)),url(${JSON.stringify(safeUrl.href)})`;
    thread.style.backgroundSize = "cover";
    thread.style.backgroundPosition = "center";
  }

  function closeConversationMenu() {
    const menu = document.querySelector(".conversation-header-dropdown");
    const toggle = document.querySelector(".conversation-menu-toggle");
    if (menu) menu.hidden = true;
    toggle?.setAttribute("aria-expanded", "false");
  }

  function closeContextMenu() {
    document.querySelector(".messaging-context-menu")?.remove();
    contextMenuConversation = null;
  }

  function setClickSuppression(kind, target) {
    if (kind === "conversation") {
      suppressConversationClick = target;
      window.setTimeout(() => {
        if (suppressConversationClick === target) suppressConversationClick = null;
      }, 3000);
    } else {
      suppressMessageClick = target;
      window.setTimeout(() => {
        if (suppressMessageClick === target) suppressMessageClick = null;
      }, 3000);
    }
  }

  function showConversationActions(item, x, y) {
    closeContextMenu();
    closeMessageMenus();
    contextMenuConversation = item;
    const menu = document.createElement("div");
    menu.className = "messaging-context-menu";
    menu.setAttribute("role", "menu");
    menu.dataset.actionsUrl = item.dataset.actionsUrl;
    menu.dataset.conversationId = item.href.match(/\/messages\/(\d+)\/?/)?.[1] || "";
    const archived = item.dataset.archived === "true";
    const pinned = item.dataset.pinned === "true";
    const actions = [
      ["delete", "Supprimer de ma liste", "fa-trash"],
      [archived ? "unarchive" : "archive", archived ? "Désarchiver" : "Archiver", "fa-box-archive"],
      [pinned ? "unpin" : "pin", pinned ? "Désépingler" : "Épingler", "fa-thumbtack"],
    ];
    actions.forEach(([action, label, icon]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.action = action;
      button.setAttribute("role", "menuitem");
      const iconElement = document.createElement("i");
      iconElement.className = `fas ${icon}`;
      iconElement.setAttribute("aria-hidden", "true");
      const text = document.createElement("span");
      text.textContent = label;
      button.append(iconElement, text);
      menu.appendChild(button);
    });
    document.body.appendChild(menu);
    menu.style.left = `${Math.max(8, Math.min(x, window.innerWidth - menu.offsetWidth - 8))}px`;
    menu.style.top = `${Math.max(8, Math.min(y, window.innerHeight - menu.offsetHeight - 8))}px`;
  }

  async function submitConversationAction(menu, action) {
    const form = document.getElementById("message-send-form");
    const payload = new FormData();
    payload.append("action", action);
    try {
      const response = await fetch(menu.dataset.actionsUrl, {
        method: "POST",
        body: payload,
        headers: {
          "X-CSRFToken": csrfToken(form),
          "X-Requested-With": "XMLHttpRequest",
        },
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Impossible de modifier la conversation.");
      const item = Array.from(list.querySelectorAll(".conversation-item"))
        .find(candidate => candidate.dataset.actionsUrl === menu.dataset.actionsUrl);
      if (action === "delete") {
        item?.remove();
        if (getPanel()?.dataset.conversationId === menu.dataset.conversationId) {
          window.location.href = root.dataset.listUrl;
        }
        return;
      }
      if (action === "archive" || action === "unarchive" || action === "pin" || action === "unpin") {
        window.location.reload();
      }
    } catch (error) {
      window.alert(error.message);
    }
  }

  document.addEventListener("click", event => {
    const action = event.target.closest(".messaging-context-menu [data-action]");
    if (action) {
      event.preventDefault();
      event.stopImmediatePropagation();
      suppressConversationClick = null;
      const menu = action.closest(".messaging-context-menu");
      const selectedAction = action.dataset.action;
      closeContextMenu();
      submitConversationAction(menu, selectedAction);
      return;
    }
    if (!event.target.closest(".messaging-context-menu")
      && !contextMenuConversation?.contains(event.target)) {
      closeContextMenu();
    }
  });

  function clearBackgroundPreview() {
    if (backgroundPreviewUrl) URL.revokeObjectURL(backgroundPreviewUrl);
    backgroundPreviewUrl = null;
    const input = document.getElementById("conversation-background-file");
    const preview = document.getElementById("conversation-background-custom-preview");
    const image = document.getElementById("conversation-background-preview-image");
    const apply = document.getElementById("conversation-background-apply");
    if (input) input.value = "";
    if (image) image.removeAttribute("src");
    if (preview) preview.hidden = true;
    if (apply) apply.hidden = true;
  }

  async function saveConversationBackground(form, payload) {
    const panel = getPanel();
    const feedback = form.querySelector("#conversation-background-feedback");
    const buttons = form.querySelectorAll("button");
    buttons.forEach(button => { button.disabled = true; });
    feedback.textContent = "Enregistrement du fond…";
    try {
      const response = await fetch(panel.dataset.backgroundSaveUrl, {
        method: "POST",
        body: payload,
        headers: { "X-CSRFToken": csrfToken(form), "X-Requested-With": "XMLHttpRequest" }
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Impossible d’enregistrer ce fond.");
      panel.dataset.backgroundPreset = data.fond;
      panel.dataset.backgroundImage = data.image_url || "";
      applyConversationBackground(panel, data.fond, data.image_url || "");
      form.querySelectorAll("[data-background-preset]").forEach(option => {
        option.setAttribute("aria-pressed", String(!data.image_url && option.dataset.backgroundPreset === data.fond));
      });
      clearBackgroundPreview();
      feedback.textContent = "Fond de conversation mis à jour.";
      document.getElementById("conversation-background-dialog")?.close();
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      buttons.forEach(button => { button.disabled = false; });
    }
  }

  function markRead() {
    const panel = getPanel();
    const form = document.getElementById("message-send-form");
    if (!panel || !form) return;
    fetch(`/messages/${panel.dataset.conversationId}/lu/`, {
      method: "POST",
      headers: { "X-CSRFToken": csrfToken(form), "X-Requested-With": "XMLHttpRequest" }
    }).catch(() => {});
  }

  function configureMessageActions(article) {
    if (article.querySelector(".message-actions-trigger")) return;
    if (!["texte", "image", "fichier", "vocal"].includes(article.dataset.messageType)) return;
    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "message-actions-trigger";
    trigger.setAttribute("aria-label", "Actions du message");
    trigger.setAttribute("aria-haspopup", "menu");
    trigger.setAttribute("aria-expanded", "false");
    trigger.innerHTML = '<i class="fas fa-ellipsis" aria-hidden="true"></i>';

    const menu = document.createElement("div");
    menu.className = "message-action-menu";
    menu.setAttribute("role", "menu");
    menu.hidden = true;
    const actions = [
      ["reply", "Répondre", "fa-reply"],
      ["share", "Partager", "fa-share-nodes"],
      ["forward", "Transférer", "fa-share"],
    ];
    actions.push([
      article.dataset.messagePinned === "true" ? "unpin" : "pin",
      article.dataset.messagePinned === "true" ? "Désépingler" : "Épingler",
      "fa-thumbtack",
    ]);
    actions.push(["delete", "Supprimer pour moi", "fa-trash"]);
    if (article.dataset.messageOwn === "true") {
      actions.push(["delete_everyone", "Supprimer pour tout le monde", "fa-trash"]);
    }
    if (["texte", "image", "fichier"].includes(article.dataset.messageType)) {
      actions.splice(1, 0, ["edit", "Modifier", "fa-pen"]);
    }
    actions.forEach(([action, label, icon]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.messageAction = action;
      button.setAttribute("role", "menuitem");
      const iconElement = document.createElement("i");
      iconElement.className = `fas ${icon}`;
      iconElement.setAttribute("aria-hidden", "true");
      const text = document.createElement("span");
      text.textContent = label;
      button.append(iconElement, text);
      menu.appendChild(button);
    });
    article.append(trigger, menu);
  }

  function initializeMessageActions(container) {
    container.querySelectorAll(".message-bubble").forEach(configureMessageActions);
  }

  function appendMessageContext(article, item) {
    if (item.transfere_de) {
      const forwarded = document.createElement("small");
      forwarded.className = "message-forwarded-label";
      forwarded.innerHTML = '<i class="fas fa-share" aria-hidden="true"></i> Message transféré';
      article.appendChild(forwarded);
    }
    if (item.reponse_a) {
      const quote = document.createElement("div");
      quote.className = "message-reply-context";
      const author = document.createElement("strong");
      author.textContent = item.reponse_a.auteur;
      const text = document.createElement("span");
      text.textContent = item.reponse_a.texte;
      quote.append(author, text);
      article.appendChild(quote);
    }
  }

  function updateMessagePinnedDisplay(article, pinned) {
    let label = article.querySelector(".message-pinned-label");
    if (pinned && !label) {
      label = document.createElement("small");
      label.className = "message-pinned-label";
      label.textContent = "Épinglé pour toi";
      article.insertBefore(label, article.querySelector("p, audio, .conversation-message-attachments, .message-meta"));
    } else if (!pinned && label) {
      label.remove();
    }
  }

  function appendMessage(item) {
    const panel = getPanel();
    const thread = document.getElementById("conversation-thread");
    if (!panel || !thread || thread.querySelector(`[data-message-id="${item.id}"]`)) return;
    const empty = thread.querySelector(".conversation-empty");
    if (empty) empty.remove();

    const article = document.createElement("article");
    article.className = "message-bubble" + (item.own ? " message-own" : "");
    article.dataset.messageId = item.id;
    article.dataset.messageType = item.type || "texte";
    article.dataset.messageText = item.texte || "";
    article.dataset.messageAuthor = item.auteur || "Brigi+ Chat";
    article.dataset.messageEdited = item.est_modifie ? "true" : "false";
    article.dataset.messageOwn = item.own ? "true" : "false";
    article.dataset.messagePinned = item.est_epingle ? "true" : "false";
    const author = document.createElement("strong");
    author.textContent = item.auteur;
    article.appendChild(author);
    updateMessagePinnedDisplay(article, item.est_epingle === true);
    appendMessageContext(article, item);

    if (item.type === "vocal" && item.vocal_id) {
      const audio = document.createElement("audio");
      audio.controls = true;
      audio.preload = "metadata";
      audio.src = document.getElementById("message-send-form").dataset.vocalStreamTemplate.replace(
        "999999",
        String(item.vocal_id)
      );
      article.appendChild(audio);
      const label = document.createElement("small");
      label.textContent = `Message vocal${item.duree ? ` · ${item.duree} s` : ""}`;
      article.appendChild(label);
    } else if (item.texte) {
      const text = document.createElement("p");
      text.className = "message-content";
      text.textContent = item.texte;
      article.appendChild(text);
    }

    (item.pieces_jointes || []).forEach(piece => {
      const url = piece.url || document.getElementById("message-send-form").dataset.pieceStreamTemplate.replace(
        "999999",
        String(piece.id)
      );
      const attachments = article.querySelector(".conversation-message-attachments")
        || document.createElement("div");
      attachments.className = "conversation-message-attachments";
      if (piece.mime?.startsWith("image/")) {
        const link = document.createElement("a");
        link.href = url;
        link.target = "_blank";
        link.rel = "noopener";
        const image = document.createElement("img");
        image.src = url;
        image.alt = piece.nom || "Image jointe";
        image.loading = "lazy";
        link.appendChild(image);
        attachments.appendChild(link);
      } else if (piece.mime?.startsWith("video/")) {
        const video = document.createElement("video");
        video.controls = true;
        video.playsInline = true;
        video.preload = "metadata";
        const source = document.createElement("source");
        source.src = url;
        source.type = piece.mime;
        video.appendChild(source);
        attachments.appendChild(video);
      } else {
        const link = document.createElement("a");
        link.className = "conversation-attachment-file";
        link.href = url;
        const icon = document.createElement("i");
        icon.className = "fas fa-file-arrow-down";
        icon.setAttribute("aria-hidden", "true");
        const label = document.createElement("span");
        label.textContent = piece.nom || "Télécharger le fichier";
        link.append(icon, label);
        attachments.appendChild(link);
      }
      if (!attachments.parentNode) article.appendChild(attachments);
    });

    const meta = document.createElement("div");
    meta.className = "message-meta";
    if (item.est_modifie) {
      const edited = document.createElement("small");
      edited.className = "message-edited-label";
      edited.textContent = "Modifié";
      meta.appendChild(edited);
    }
    const time = document.createElement("time");
    time.textContent = new Date(item.date).toLocaleString("fr-FR");
    meta.appendChild(time);
    article.appendChild(meta);
    configureMessageActions(article);
    thread.appendChild(article);
    thread.scrollTop = thread.scrollHeight;
  }

  async function pollMessages() {
    const panel = getPanel();
    const thread = document.getElementById("conversation-thread");
    if (!panel || !thread) return;
    const conversationId = panel.dataset.conversationId;
    const lastId = Math.max(0, ...Array.from(
      thread.querySelectorAll("[data-message-id]"),
      message => Number(message.dataset.messageId)
    ));
    try {
      const params = new URLSearchParams({ after: String(lastId) });
      if (modifiedAfterCursor) params.set("modified_after", modifiedAfterCursor);
      const response = await fetch(`${panel.dataset.pollUrl}?${params}`, {
        headers: { "X-Requested-With": "XMLHttpRequest" }
      });
      if (!response.ok) throw new Error("Impossible d’actualiser les messages.");
      const data = await response.json();
      if (getPanel()?.dataset.conversationId !== conversationId) return;
      modifiedAfterCursor = data.cursor || modifiedAfterCursor;
      (data.items || []).forEach(appendMessage);
      (data.modified || []).forEach(item => {
        const existing = thread.querySelector(`[data-message-id="${item.id}"]`);
        if (existing) updateEditedMessage(existing, item);
      });
      (data.deleted || []).forEach(id => {
        thread.querySelector(`[data-message-id="${Number(id)}"]`)?.remove();
      });
      if (!thread.querySelector(".message-bubble") && !thread.querySelector(".conversation-empty")) {
        const empty = document.createElement("p");
        empty.className = "conversation-empty";
        empty.textContent = "Aucun message dans cette conversation.";
        thread.appendChild(empty);
      }
      if ((data.items || []).length) markRead();
    } catch (error) {
      const feedback = document.getElementById("message-feedback");
      if (feedback) feedback.textContent = error.message;
    }
  }

  function clearAttachments() {
    selectedAttachments.forEach(item => URL.revokeObjectURL(item.previewUrl));
    selectedAttachments = [];
    const form = document.getElementById("message-send-form");
    const input = form?.querySelector("#message-attachments");
    const preview = form?.querySelector("#message-attachment-preview");
    if (input) input.value = "";
    if (preview) {
      preview.replaceChildren();
      preview.hidden = true;
    }
  }

  function clearReply() {
    pendingReply = null;
    const preview = document.getElementById("message-reply-preview");
    const input = document.getElementById("message-reply-to");
    if (preview) preview.hidden = true;
    if (input) input.value = "";
  }

  function beginReply(article) {
    if (editingMessageId !== null) cancelEditing();
    pendingReply = {
      id: article.dataset.messageId,
      author: article.dataset.messageAuthor || "Brigi+ Chat",
      text: article.dataset.messageText
        || (article.dataset.messageType === "vocal" ? "Message vocal"
          : article.dataset.messageType === "image" ? "Image"
            : article.dataset.messageType === "fichier" ? "Pièce jointe" : "Message sans texte")
    };
    const preview = document.getElementById("message-reply-preview");
    const form = document.getElementById("message-send-form");
    if (!preview || !form) return;
    form.querySelector("#message-reply-to").value = pendingReply.id;
    form.querySelector("#message-reply-author").textContent = pendingReply.author;
    form.querySelector("#message-reply-text").textContent = pendingReply.text;
    preview.hidden = false;
    form.querySelector("#message-texte").focus();
  }

  function cancelEditing(restoreDraft) {
    if (editingMessageId === null) return;
    const form = document.getElementById("message-send-form");
    const input = form?.querySelector("#message-texte");
    const send = form?.querySelector(".conversation-send-button");
    const attachments = form?.querySelector("#message-attachments");
    const attachmentButton = form?.querySelector(".conversation-attachment-button");
    const voice = form?.querySelector("#message-voice-button");
    const cancel = form?.querySelector("#message-cancel-edit");
    if (input && restoreDraft !== false) input.value = draftBeforeEdit;
    if (attachments) attachments.disabled = false;
    if (attachmentButton) attachmentButton.classList.remove("is-disabled");
    if (voice) voice.disabled = false;
    if (cancel) cancel.hidden = true;
    if (send) {
      send.title = "Envoyer";
      send.setAttribute("aria-label", "Envoyer le message");
      send.querySelector("i").className = "fas fa-paper-plane";
    }
    editingMessageId = null;
    draftBeforeEdit = "";
    const feedback = form?.querySelector("#message-feedback");
    if (feedback) feedback.textContent = "";
  }

  function beginEditing(article) {
    if (!["texte", "image", "fichier"].includes(article.dataset.messageType)) return;
    if (editingMessageId !== null) cancelEditing();
    const form = document.getElementById("message-send-form");
    if (!form) return;
    const input = form.querySelector("#message-texte");
    draftBeforeEdit = input.value;
    clearReply();
    clearAttachments();
    editingMessageId = article.dataset.messageId;
    input.value = article.dataset.messageText || "";
    form.querySelector("#message-attachments").disabled = true;
    form.querySelector(".conversation-attachment-button").classList.add("is-disabled");
    form.querySelector("#message-voice-button").disabled = true;
    form.querySelector("#message-cancel-edit").hidden = false;
    const send = form.querySelector(".conversation-send-button");
    send.title = "Enregistrer les modifications";
    send.setAttribute("aria-label", "Enregistrer les modifications");
    send.querySelector("i").className = "fas fa-check";
    form.querySelector("#message-feedback").textContent = "Modification du message sélectionné.";
    closeMessageMenus();
    input.focus();
  }

  function updateEditedMessage(article, message) {
    article.dataset.messageText = message.texte || "";
    article.dataset.messageEdited = "true";
    let content = article.querySelector(".message-content");
    const meta = article.querySelector(".message-meta");
    if (message.texte) {
      if (!content) {
        content = document.createElement("p");
        content.className = "message-content";
        article.insertBefore(content, article.querySelector(".conversation-message-attachments") || meta);
      }
      content.textContent = message.texte;
    } else if (content) {
      content.remove();
    }
    if (meta && !meta.querySelector(".message-edited-label")) {
      const label = document.createElement("small");
      label.className = "message-edited-label";
      label.textContent = "Modifié";
      meta.prepend(label);
    }
  }

  async function shareMessage(article) {
    const form = document.getElementById("message-send-form");
    const feedback = form?.querySelector("#message-feedback");
    const attachmentText = article.querySelector(".conversation-message-attachments")?.innerText.trim();
    const text = article.dataset.messageText.trim()
      || attachmentText
      || (article.dataset.messageType === "vocal" ? "Message vocal" : "Message partagé depuis BrigiChat");
    try {
      if (navigator.share) {
        await navigator.share({ title: "Message BrigiChat", text });
        if (feedback) feedback.textContent = "Message partagé.";
      } else if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
        if (feedback) feedback.textContent = "Le contenu du message a été copié.";
      } else {
        window.prompt("Copiez le contenu du message :", text);
      }
    } catch (error) {
      if (error.name !== "AbortError" && feedback) feedback.textContent = error.message;
    }
  }

  function openForwardDialog(article) {
    const dialog = document.getElementById("message-forward-dialog");
    if (!dialog || !dialog.querySelector("#message-forward-destination")) {
      const feedback = document.getElementById("message-feedback");
      if (feedback) feedback.textContent = "Aucune autre conversation n’est disponible pour ce transfert.";
      return;
    }
    forwardMessageId = article.dataset.messageId;
    if (feedback) feedback.textContent = "";
    dialog.showModal();
  }

  function closeMessageMenus() {
    document.querySelectorAll(".message-action-menu:not([hidden])").forEach(menu => {
      menu.hidden = true;
      menu.parentElement.querySelector(".message-actions-trigger")?.setAttribute("aria-expanded", "false");
    });
  }

  function toggleMessageMenu(article, trigger) {
    const menu = article.querySelector(".message-action-menu");
    if (!menu) return;
    const shouldOpen = menu.hidden;
    closeMessageMenus();
    menu.hidden = !shouldOpen;
    trigger?.setAttribute("aria-expanded", String(shouldOpen));
  }

  async function submitMessageAction(article, actionButton) {
    const panel = getPanel();
    const form = document.getElementById("message-send-form");
    const feedback = document.getElementById("message-feedback");
    if (!panel || !form) return;
    const action = actionButton.dataset.messageAction;
    const url = panel.dataset.messageActionsTemplate.replace(
      "999999",
      article.dataset.messageId
    );
    const payload = new FormData();
    payload.append("action", action);
    actionButton.disabled = true;
    try {
      const response = await fetch(url, {
        method: "POST",
        body: payload,
        headers: {
          "X-CSRFToken": csrfToken(form),
          "X-Requested-With": "XMLHttpRequest",
        },
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Impossible de modifier le message.");
      if (action === "delete" || action === "delete_everyone") {
        article.remove();
        const thread = document.getElementById("conversation-thread");
        if (thread && !thread.querySelector(".message-bubble")) {
          const empty = document.createElement("p");
          empty.className = "conversation-empty";
          empty.textContent = "Aucun message dans cette conversation.";
          thread.appendChild(empty);
        }
        if (feedback) {
          feedback.textContent = action === "delete_everyone"
            ? "Message supprimé pour tout le monde."
            : "Message supprimé pour toi.";
        }
        return;
      }
      const pinned = data.epingle === true;
      article.dataset.messagePinned = String(pinned);
      updateMessagePinnedDisplay(article, pinned);
      const pinAction = article.querySelector('[data-message-action="pin"],[data-message-action="unpin"]');
      if (pinAction) {
        pinAction.dataset.messageAction = pinned ? "unpin" : "pin";
        const text = pinAction.querySelector("span");
        if (text) text.textContent = pinned ? "Désépingler" : "Épingler";
      }
      if (feedback) feedback.textContent = pinned ? "Message épinglé pour toi." : "Message désépinglé.";
    } catch (error) {
      if (feedback) feedback.textContent = error.message;
      else window.alert(error.message);
    } finally {
      actionButton.disabled = false;
    }
  }

  function formatFileSize(size) {
    if (size < 1024 * 1024) return `${Math.max(1, Math.round(size / 1024))} Ko`;
    return `${(size / (1024 * 1024)).toFixed(1)} Mo`;
  }

  function renderAttachmentPreview(form) {
    const preview = form.querySelector("#message-attachment-preview");
    if (!preview) return;
    preview.replaceChildren();
    preview.hidden = selectedAttachments.length === 0;
    selectedAttachments.forEach((item, index) => {
      const chip = document.createElement("div");
      chip.className = "conversation-attachment-chip";
      if (item.file.type.startsWith("image/")) {
        const image = document.createElement("img");
        image.src = item.previewUrl;
        image.alt = "";
        chip.appendChild(image);
      } else if (item.file.type.startsWith("video/")) {
        const video = document.createElement("video");
        video.src = item.previewUrl;
        video.muted = true;
        video.preload = "metadata";
        chip.appendChild(video);
      } else {
        const icon = document.createElement("i");
        icon.className = "fas fa-file";
        icon.setAttribute("aria-hidden", "true");
        chip.appendChild(icon);
      }
      const name = document.createElement("span");
      name.textContent = `${item.file.name} · ${formatFileSize(item.file.size)}`;
      chip.appendChild(name);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "conversation-attachment-remove";
      remove.dataset.attachmentIndex = String(index);
      remove.setAttribute("aria-label", `Retirer ${item.file.name}`);
      remove.textContent = "×";
      chip.appendChild(remove);
      preview.appendChild(chip);
    });
  }

  document.addEventListener("change", event => {
    const input = event.target.closest("#message-attachments");
    if (!input) return;
    const form = input.closest("#message-send-form");
    const feedback = form.querySelector("#message-feedback");
    const files = Array.from(input.files || []);
    input.value = "";
    const total = selectedAttachments.reduce((sum, item) => sum + item.file.size, 0)
      + files.reduce((sum, file) => sum + file.size, 0);
    if (selectedAttachments.length + files.length > 5) {
      feedback.textContent = "Vous pouvez joindre au maximum 5 fichiers.";
      return;
    }
    if (total > 100 * 1024 * 1024) {
      feedback.textContent = "La taille totale des pièces jointes ne doit pas dépasser 100 Mo.";
      return;
    }
    selectedAttachments.push(...files.map(file => ({
      file,
      previewUrl: URL.createObjectURL(file)
    })));
    feedback.textContent = "";
    renderAttachmentPreview(form);
  });

  document.addEventListener("change", event => {
    const input = event.target.closest("#conversation-background-file");
    if (!input) return;
    const file = input.files?.[0];
    const feedback = document.getElementById("conversation-background-feedback");
    if (!file) return;
    if (!["image/jpeg", "image/png"].includes(file.type) || file.size > 2 * 1024 * 1024) {
      input.value = "";
      if (feedback) feedback.textContent = "Choisissez une image JPG ou PNG de 2 Mo maximum.";
      return;
    }
    if (backgroundPreviewUrl) URL.revokeObjectURL(backgroundPreviewUrl);
    backgroundPreviewUrl = URL.createObjectURL(file);
    const preview = document.getElementById("conversation-background-custom-preview");
    const image = document.getElementById("conversation-background-preview-image");
    const apply = document.getElementById("conversation-background-apply");
    image.src = backgroundPreviewUrl;
    preview.hidden = false;
    apply.hidden = false;
    if (feedback) feedback.textContent = "";
  });

  document.addEventListener("click", event => {
    const remove = event.target.closest(".conversation-attachment-remove");
    if (!remove) return;
    const index = Number(remove.dataset.attachmentIndex);
    const [item] = selectedAttachments.splice(index, 1);
    if (item) URL.revokeObjectURL(item.previewUrl);
    const form = remove.closest("#message-send-form");
    if (form) renderAttachmentPreview(form);
  });

  document.addEventListener("click", event => {
    const target = event.target;
    const clickedMessage = target.closest(".message-bubble");
    if (suppressMessageClick
      && clickedMessage === suppressMessageClick
      && !target.closest(".message-action-menu, .message-actions-trigger")) {
      suppressMessageClick = null;
      event.preventDefault();
      return;
    }
    const menuToggle = target.closest(".conversation-menu-toggle");
    if (menuToggle) {
      const menu = menuToggle.parentElement.querySelector(".conversation-header-dropdown");
      const opening = menu.hidden;
      closeConversationMenu();
      menu.hidden = !opening;
      menuToggle.setAttribute("aria-expanded", String(opening));
      return;
    }
    if (target.closest("[data-open-background]")) {
      closeConversationMenu();
      document.getElementById("conversation-background-dialog")?.showModal();
      return;
    }
    const leaveGroupButton = target.closest("[data-leave-group-url]");
    if (leaveGroupButton) {
      closeConversationMenu();
      leaveGroup(leaveGroupButton);
      return;
    }
    const backgroundOption = target.closest("[data-background-preset]");
    if (backgroundOption && backgroundOption.classList.contains("conversation-background-option")) {
      const form = document.getElementById("conversation-background-form");
      const feedback = form.querySelector("#conversation-background-feedback");
      clearBackgroundPreview();
      const payload = new FormData();
      payload.append("fond", backgroundOption.dataset.backgroundPreset);
      saveConversationBackground(form, payload);
      if (feedback) feedback.textContent = "Enregistrement du fond…";
      return;
    }
    if (target.closest("[data-close-background]")) {
      document.getElementById("conversation-background-dialog")?.close();
      clearBackgroundPreview();
      return;
    }
    const backgroundDialog = document.getElementById("conversation-background-dialog");
    if (backgroundDialog && target === backgroundDialog) {
      backgroundDialog.close();
      clearBackgroundPreview();
      return;
    }
    if (target.closest("[data-call-type], .conversation-block-button")) {
      closeConversationMenu();
      return;
    }
    if (!target.closest(".conversation-header-menu")) closeConversationMenu();

    const conversationAction = target.closest("[data-conversation-action]");
    if (conversationAction) {
      const panel = getPanel();
      closeConversationMenu();
      if (panel) {
        submitConversationAction({
          dataset: {
            actionsUrl: panel.dataset.conversationActionsUrl,
            conversationId: panel.dataset.conversationId,
          },
        }, conversationAction.dataset.conversationAction);
      }
      return;
    }

    const actionButton = target.closest("[data-message-action]");
    if (actionButton) {
      suppressMessageClick = null;
      const article = actionButton.closest(".message-bubble");
      closeMessageMenus();
      if (actionButton.dataset.messageAction === "reply") beginReply(article);
      if (actionButton.dataset.messageAction === "edit") beginEditing(article);
      if (actionButton.dataset.messageAction === "share") shareMessage(article);
      if (actionButton.dataset.messageAction === "forward") openForwardDialog(article);
      if (actionButton.dataset.messageAction === "delete_everyone"
        && !window.confirm("Supprimer ce message pour tout le monde ?")) return;
      if (["delete", "delete_everyone", "pin", "unpin"].includes(actionButton.dataset.messageAction)) {
        submitMessageAction(article, actionButton);
      }
      return;
    }

    const trigger = target.closest(".message-actions-trigger");
    if (trigger) {
      suppressMessageClick = null;
      toggleMessageMenu(trigger.closest(".message-bubble"), trigger);
      return;
    }

    if (target.closest("#message-cancel-reply")) {
      clearReply();
      return;
    }
    if (target.closest("#message-cancel-edit")) {
      cancelEditing();
      return;
    }
    if (target.closest("[data-close-forward]")) {
      document.getElementById("message-forward-dialog")?.close();
      forwardMessageId = null;
      return;
    }

    const dialog = document.getElementById("message-forward-dialog");
    if (dialog && target === dialog) {
      dialog.close();
      forwardMessageId = null;
      return;
    }

    const article = target.closest(".message-bubble");
    const interactive = target.closest("a,button,audio,video,input,select,textarea");
    if (article && !interactive && !window.getSelection()?.toString()) {
      toggleMessageMenu(article, article.querySelector(".message-actions-trigger"));
      return;
    }
    closeMessageMenus();
  });

  document.addEventListener("pointerdown", event => {
    const article = event.target.closest(".message-bubble");
    if (!article || event.button !== 0
      || event.target.closest("a,button,audio,video,input,select,textarea,.message-action-menu")) return;
    window.clearTimeout(messagePressTimer);
    messagePressStart = { x: event.clientX, y: event.clientY };
    messagePressTimer = window.setTimeout(() => {
      setClickSuppression("message", article);
      const trigger = article.querySelector(".message-actions-trigger");
      if (article.querySelector(".message-action-menu")?.hidden) {
        toggleMessageMenu(article, trigger);
      }
    }, 500);
  });
  document.addEventListener("pointerup", () => {
    window.clearTimeout(messagePressTimer);
    messagePressStart = null;
  });
  document.addEventListener("pointercancel", () => {
    window.clearTimeout(messagePressTimer);
    messagePressStart = null;
  });
  document.addEventListener("pointermove", event => {
    if (messagePressStart
      && Math.hypot(event.clientX - messagePressStart.x, event.clientY - messagePressStart.y) > 12) {
      window.clearTimeout(messagePressTimer);
      messagePressStart = null;
    }
  });
  document.addEventListener("contextmenu", event => {
    const article = event.target.closest(".message-bubble");
    if (!article || event.target.closest("a,button,audio,video,input,select,textarea")) return;
    event.preventDefault();
    setClickSuppression("message", article);
    closeMessageMenus();
    const trigger = article.querySelector(".message-actions-trigger");
    if (article.querySelector(".message-action-menu")?.hidden) {
      toggleMessageMenu(article, trigger);
    }
  });

  document.addEventListener("submit", async event => {
    const backgroundForm = event.target.closest("#conversation-background-form");
    if (backgroundForm) {
      event.preventDefault();
      const input = backgroundForm.querySelector("#conversation-background-file");
      if (!input.files?.length) return;
      const payload = new FormData(backgroundForm);
      payload.append("fond", "classique");
      await saveConversationBackground(backgroundForm, payload);
      return;
    }

    const forwardForm = event.target.closest("#message-forward-form");
    if (forwardForm) {
      event.preventDefault();
      const feedback = forwardForm.querySelector("#message-forward-feedback");
      const submit = forwardForm.querySelector('[type="submit"]');
      const panel = getPanel();
      if (!forwardMessageId || !panel) {
        feedback.textContent = "Sélectionnez un message à transférer.";
        return;
      }
      submit.disabled = true;
      feedback.textContent = "";
      try {
        const url = panel.dataset.messageForwardTemplate.replace("999999", String(forwardMessageId));
        const response = await fetch(url, {
          method: "POST",
          body: new FormData(forwardForm),
          headers: { "X-CSRFToken": csrfToken(forwardForm), "X-Requested-With": "XMLHttpRequest" }
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Le transfert a échoué.");
        document.getElementById("message-forward-dialog").close();
        forwardMessageId = null;
        const messageFeedback = document.getElementById("message-feedback");
        if (messageFeedback) messageFeedback.textContent = "Message transféré.";
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        submit.disabled = false;
      }
      return;
    }

    const form = event.target.closest("#message-send-form");
    if (!form) return;
    event.preventDefault();
    const input = form.querySelector("#message-texte");
    const send = form.querySelector(".conversation-send-button");
    const feedback = form.querySelector("#message-feedback");
    if (editingMessageId === null && !input.value.trim() && !selectedAttachments.length) return;
    send.disabled = true;
    feedback.textContent = "";
    try {
      if (editingMessageId !== null) {
        const panel = getPanel();
        const article = document.querySelector(`[data-message-id="${editingMessageId}"]`);
        if (!panel || !article) throw new Error("Le message à modifier n’est plus affiché.");
        const url = panel.dataset.messageEditTemplate.replace("999999", String(editingMessageId));
        const payload = new FormData();
        payload.append("texte", input.value);
        const response = await fetch(url, {
          method: "POST",
          body: payload,
          headers: { "X-CSRFToken": csrfToken(form), "X-Requested-With": "XMLHttpRequest" }
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "La modification a échoué.");
        updateEditedMessage(article, data);
        cancelEditing();
        feedback.textContent = "Message modifié.";
        return;
      }

      const payload = new FormData(form);
      selectedAttachments.forEach(item => payload.append("attachments", item.file, item.file.name));
      const response = await fetch(form.action, {
        method: "POST",
        body: payload,
        headers: { "X-CSRFToken": csrfToken(form), "X-Requested-With": "XMLHttpRequest" }
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Envoi impossible.");
      appendMessage({
        id: data.id,
        auteur: data.auteur,
        texte: data.texte,
        date: data.date,
        type: data.type || "texte",
        pieces_jointes: data.pieces_jointes || [],
        reponse_a: data.reponse_a,
        transfere_de: data.transfere_de,
        est_modifie: data.est_modifie,
        own: true
      });
      input.value = "";
      clearAttachments();
      clearReply();
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      send.disabled = false;
      input.focus();
    }
  });

  document.addEventListener("keydown", event => {
    if (event.key === "Escape") closeConversationMenu();
    if (event.key !== "Enter" || event.shiftKey || !event.target.matches("#message-texte")) return;
    event.preventDefault();
    event.target.closest("form").requestSubmit();
  });

  async function toggleRecording(button) {
    const form = button.closest("#message-send-form");
    const feedback = form.querySelector("#message-feedback");
    if (recorder && recorder.state === "recording") {
      recorder.stop();
      button.disabled = true;
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      feedback.textContent = "L’enregistrement vocal n’est pas pris en charge par ce navigateur.";
      return;
    }
    try {
      recorderStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = ["audio/webm", "audio/ogg", "audio/mp4", "audio/wav"]
        .find(type => MediaRecorder.isTypeSupported(type));
      recorder = mimeType ? new MediaRecorder(recorderStream, { mimeType }) : new MediaRecorder(recorderStream);
      recorderChunks = [];
      recorder.ondataavailable = event => {
        if (event.data.size) recorderChunks.push(event.data);
      };
      recorder.onstop = async () => {
        clearTimeout(recordingTimer);
        const duration = Math.max(1, Math.ceil((Date.now() - recorderStartedAt) / 1000));
        const blob = new Blob(recorderChunks, { type: recorder.mimeType || "audio/webm" });
        recorderStream.getTracks().forEach(track => track.stop());
        recorderStream = null;
        recorder = null;
        button.disabled = false;
        button.classList.remove("is-recording");
        button.setAttribute("aria-label", "Enregistrer un message vocal");
        button.title = "Message vocal";
        if (blob.size > 5 * 1024 * 1024) {
          feedback.textContent = "Le vocal dépasse la taille maximale de 5 Mo.";
          return;
        }
        feedback.textContent = "Envoi du message vocal…";
        const ext = blob.type.split(";")[0].split("/")[1] || "webm";
        const payload = new FormData();
        payload.append("audio", blob, `message-vocal.${ext}`);
        payload.append("duree", String(duration));
        payload.append("reply_to", form.querySelector("#message-reply-to")?.value || "");
        try {
          const response = await fetch(form.dataset.vocalUrl, {
            method: "POST",
            body: payload,
            headers: { "X-CSRFToken": csrfToken(form), "X-Requested-With": "XMLHttpRequest" }
          });
          const data = await response.json();
          if (!response.ok) throw new Error(data.error || "Envoi du vocal impossible.");
          appendMessage({ ...data, own: true });
          clearReply();
          feedback.textContent = "";
        } catch (error) {
          feedback.textContent = error.message;
        }
      };
      recorder.start();
      recorderStartedAt = Date.now();
      button.classList.add("is-recording");
      button.setAttribute("aria-label", "Arrêter et envoyer le message vocal");
      button.title = "Arrêter et envoyer";
      feedback.textContent = "Enregistrement… Cliquez à nouveau pour envoyer.";
      recordingTimer = setTimeout(() => {
        if (recorder?.state === "recording") recorder.stop();
      }, 300000);
    } catch (error) {
      feedback.textContent = `Accès au microphone impossible : ${error.message}`;
      if (recorderStream) recorderStream.getTracks().forEach(track => track.stop());
      recorderStream = null;
    }
  }

  document.addEventListener("click", event => {
    const voice = event.target.closest("#message-voice-button");
    if (voice) {
      toggleRecording(voice);
      return;
    }
    const callButton = event.target.closest("[data-call-type]");
    if (callButton) {
      startCall(callButton.dataset.callType);
      return;
    }
    const blockButton = event.target.closest(".conversation-block-button");
    if (blockButton) blockUser(blockButton);
  });

  async function blockUser(button) {
    if (!window.confirm("Bloquer cette personne ? Elle sera retirée de vos abonnements.")) return;
    const form = document.getElementById("message-send-form");
    const feedback = document.getElementById("message-feedback");
    button.disabled = true;
    try {
      const response = await fetch(button.dataset.blockUrl, {
        method: "POST",
        headers: {
          "X-CSRFToken": csrfToken(form),
          "X-Requested-With": "XMLHttpRequest"
        }
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Impossible de bloquer cette personne.");
      button.title = "Personne bloquée";
      button.setAttribute("aria-label", "Personne bloquée");
      if (feedback) feedback.textContent = "Cette personne a été bloquée.";
    } catch (error) {
      button.disabled = false;
      if (feedback) feedback.textContent = error.message;
    }
  }

  async function leaveGroup(button) {
    if (!window.confirm("Voulez-vous vraiment quitter ce groupe ?")) return;
    const form = document.getElementById("message-send-form");
    const feedback = document.getElementById("message-feedback");
    button.disabled = true;
    try {
      const response = await fetch(button.dataset.leaveGroupUrl, {
        method: "POST",
        headers: {
          "X-CSRFToken": csrfToken(form),
          "X-Requested-With": "XMLHttpRequest"
        }
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Impossible de quitter ce groupe.");
      window.location.assign(getPanel()?.dataset.conversationsUrl || "/messages/");
    } catch (error) {
      button.disabled = false;
      if (feedback) feedback.textContent = error.message;
    }
  }

  function callElements() {
    return {
      overlay,
      titre: document.getElementById("appelTitre"),
      statut: document.getElementById("appelStatut"),
      duree: document.getElementById("appelDuree"),
      videoBox: document.getElementById("appelVideos"),
      videoLocal: document.getElementById("appelVideoLocal"),
      videoDistant: document.getElementById("appelVideoDistant"),
      micro: document.getElementById("appelMicro"),
      camera: document.getElementById("appelCamera"),
      raccrocher: document.getElementById("appelRaccrocher")
    };
  }

  async function startCall(type, incoming) {
    if (activeCall || !window.BrigiAppel) return;
    const panel = getPanel();
    if (!incoming && !panel) return;
    activeCall = new window.BrigiAppel({
      convId: incoming ? incoming.conv_id : panel.dataset.conversationId,
      type: incoming ? incoming.type : type,
      appelId: incoming ? incoming.id : null,
      role: incoming ? "recepteur" : "initiateur",
      autoAccept: Boolean(incoming),
      username: root.dataset.currentUsername,
      els: callElements(),
      onClose: () => { activeCall = null; }
    });
    await activeCall.demarrer();
  }

  const elements = callElements();
  elements.micro?.addEventListener("click", () => activeCall?.toggleMedia("micro_coupe"));
  elements.camera?.addEventListener("click", () => activeCall?.toggleMedia("camera_coupee"));
  elements.raccrocher?.addEventListener("click", () => activeCall?.raccrocher());

  async function checkIncomingCall() {
    if (activeCall) return;
    try {
      const response = await fetch("/appels/etat/en-attente/", {
        headers: { "X-Requested-With": "XMLHttpRequest" }
      });
      if (!response.ok) throw new Error("Vérification des appels impossible.");
      const data = await response.json();
      if (!data.appel) return;
      const type = data.appel.type === "video" ? "vidéo" : "audio";
      if (window.confirm(`${data.appel.initiateur} vous appelle (${type}). Accepter ?`)) {
        await startCall(null, data.appel);
      } else {
        await fetch(`/appels/${data.appel.id}/refuser/`, {
          method: "POST",
          headers: {
            "X-CSRFToken": csrfToken(document.querySelector("#message-send-form")),
            "X-Requested-With": "XMLHttpRequest"
          }
        });
      }
    } catch (error) {
      console.error(error);
    }
  }

  if (getPanel()) {
    initializeMessageActions(main);
    applyConversationBackground(getPanel());
    modifiedAfterCursor = getPanel().dataset.modifiedCursor || null;
    markRead();
  }
  pollMessages();
  checkIncomingCall();
  setInterval(pollMessages, 5000);
  setInterval(checkIncomingCall, 4000);
})();
