// Reads a description aloud with the phone's own voice, which is free and works offline. iPhones
// come with a Greek voice; if the phone has none for the text's language, the button says so.
(() => {
  "use strict";

  if (!("speechSynthesis" in window)) return;

  const voiceFor = (lang) => {
    const voices = speechSynthesis.getVoices();
    return (
      voices.find((voice) => voice.lang.toLowerCase().startsWith(`${lang}-`)) ||
      voices.find((voice) => voice.lang.toLowerCase() === lang)
    );
  };

  const bind = (button) => {
    const text = document.getElementById(button.dataset.listen);
    if (!text || button.dataset.listenBound) return;
    button.dataset.listenBound = "1";
    const lang = button.dataset.listenLang || document.documentElement.lang;
    const listenLabel = button.textContent;
    button.hidden = false;

    const reset = () => {
      button.textContent = listenLabel;
      button.setAttribute("aria-pressed", "false");
    };

    button.addEventListener("click", () => {
      if (speechSynthesis.speaking) {
        speechSynthesis.cancel();
        reset();
        return;
      }
      const voice = voiceFor(lang);
      if (!voice && speechSynthesis.getVoices().length) {
        button.textContent = button.dataset.noVoice;
        return;
      }
      const utterance = new SpeechSynthesisUtterance(text.textContent);
      utterance.lang = voice ? voice.lang : lang;
      if (voice) utterance.voice = voice;
      utterance.onend = reset;
      utterance.onerror = reset;
      speechSynthesis.speak(utterance);
      button.textContent = button.dataset.stopLabel;
      button.setAttribute("aria-pressed", "true");
    });
  };
  // Pages that add descriptions later (the map's sheet) call this for the new part.
  const bindAll = (root = document) => root.querySelectorAll("[data-listen]").forEach(bind);
  bindAll();
  window.appListen = { bindAll, stop: () => speechSynthesis.cancel() };

  // Speech carries on after leaving the page unless stopped.
  window.addEventListener("pagehide", () => speechSynthesis.cancel());
})();
