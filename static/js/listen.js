// Reads a description aloud with the phone's own voice, which is free and works offline. iPhones
// come with a Greek voice; if the phone has none for the text's language, the button says so.
(() => {
  "use strict";

  if (!("speechSynthesis" in window)) return;
  const synth = window.speechSynthesis;

  // Phones load their voices a moment after the page, and some only once asked, so ask now and
  // keep the list up to date. Some Android phones name them "el_GR" instead of "el-GR".
  let voices = synth.getVoices();
  synth.addEventListener?.("voiceschanged", () => {
    voices = synth.getVoices();
  });
  // iPhones and iPads, including iPads that present themselves as a Mac.
  const apple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const tag = (voice) => voice.lang.toLowerCase().replace("_", "-");
  const voiceFor = (lang) => {
    if (!voices.length) voices = synth.getVoices();
    const matching = voices.filter((voice) => tag(voice) === lang || tag(voice).startsWith(`${lang}-`));
    return matching.find((voice) => voice.localService && voice.default) || matching.find((voice) => voice.localService) || matching[0];
  };

  // Chrome stops a long utterance after about 15 seconds, so the text is read sentence by sentence.
  const pieces = (text) => {
    const sentences = text.replace(/\s+/g, " ").trim().match(/[^.!?;·]+[.!?;·]*\s*/g) || [text];
    const out = [];
    for (const sentence of sentences) {
      const last = out.length - 1;
      if (last >= 0 && out[last].length + sentence.length < 220) out[last] += sentence;
      else out.push(sentence);
    }
    return out.map((piece) => piece.trim()).filter(Boolean);
  };

  // Kept here while speaking: a browser can otherwise drop them half way and go quiet.
  let speaking = [];
  let active = null;

  const bind = (button) => {
    const text = document.getElementById(button.dataset.listen);
    if (!text || button.dataset.listenBound) return;
    button.dataset.listenBound = "1";
    const lang = (button.dataset.listenLang || document.documentElement.lang || "en").toLowerCase();
    const listenLabel = button.textContent;
    button.hidden = false;

    const reset = () => {
      button.textContent = listenLabel;
      button.setAttribute("aria-pressed", "false");
      if (active === button) {
        active = null;
        speaking = [];
      }
    };
    const fail = (message) => {
      reset();
      button.textContent = message;
      setTimeout(() => {
        if (button.textContent === message) button.textContent = listenLabel;
      }, 4000);
    };

    button.addEventListener("click", () => {
      if (active === button) {
        synth.cancel();
        reset();
        return;
      }
      // Another description may still be reading, or the phone may have paused speech when the
      // app went to the background.
      if (synth.speaking || synth.pending) synth.cancel();
      if (synth.paused) synth.resume();
      active?.dispatchEvent(new Event("app-listen-reset"));

      const voice = voiceFor(lang);
      if (!voice && voices.length) {
        fail(button.dataset.noVoice);
        return;
      }
      // An iPhone mutes the voice when its ring switch is on silent, without any error; asking for
      // "playback" sound (Safari 17 and later) lets it play like a video does.
      try {
        if (navigator.audioSession) navigator.audioSession.type = "playback";
      } catch {
        // Older phones: the silent switch still applies, and the check below says so.
      }
      const parts = pieces(text.textContent);
      let started = false;
      speaking = parts.map((part, index) => {
        const utterance = new SpeechSynthesisUtterance(part);
        // iPhones list better voices that aren't downloaded yet, and choosing one of those plays
        // nothing, so the iPhone picks its own voice for the language. Other phones get the voice.
        utterance.lang = voice ? voice.lang.replace("_", "-") : lang;
        if (voice && !apple) utterance.voice = voice;
        utterance.onstart = () => {
          started = true;
        };
        if (index === parts.length - 1) utterance.onend = reset;
        utterance.onerror = (event) => {
          // Stopping on purpose also reports an error; only a real failure says so.
          if (event.error === "interrupted" || event.error === "canceled") return;
          fail(button.dataset.failed || button.dataset.noVoice);
        };
        return utterance;
      });
      active = button;
      button.textContent = button.dataset.stopLabel;
      button.setAttribute("aria-pressed", "true");
      speaking.forEach((utterance) => synth.speak(utterance));
      // Some phones neither speak nor report an error; after a few seconds the button says so.
      setTimeout(() => {
        if (!started && active === button) {
          synth.cancel();
          fail(button.dataset.failed || button.dataset.noVoice);
        }
      }, 4000);
    });
    button.addEventListener("app-listen-reset", reset);
  };
  // Pages that add descriptions later (the map's sheet) call this for the new part.
  const bindAll = (root = document) => root.querySelectorAll("[data-listen]").forEach(bind);
  bindAll();
  window.appListen = {
    bindAll,
    stop: () => {
      synth.cancel();
      active?.dispatchEvent(new Event("app-listen-reset"));
    },
  };

  // Speech carries on after leaving the page unless stopped.
  window.addEventListener("pagehide", () => synth.cancel());
})();
