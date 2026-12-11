// Speak a message instead of typing it, and have a reply read out. Both use the browser's own
// Web Speech API, so nothing extra is installed; where a browser lacks one, its button stays hidden.
// (Chrome sends speech to Google's servers to turn it into text; Safari and Edge use their own.)

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
export const canListen = !!Recognition;
export const canSpeak = "speechSynthesis" in window && typeof SpeechSynthesisUtterance === "function";

// Dictation into a text box. Returns a function that starts or stops it.
export function dictation(button, box, onState = () => {}) {
  if (!canListen) return null;
  let rec = null;
  const stop = () => { rec?.stop(); };
  const start = () => {
    rec = new Recognition();
    rec.lang = navigator.language || "en-US";
    rec.interimResults = true;
    rec.continuous = false;
    const before = box.value ? `${box.value.trimEnd()} ` : "";
    rec.onresult = (e) => {
      box.value = before + [...e.results].map((r) => r[0].transcript).join("");
      box.dispatchEvent(new Event("input"));
    };
    rec.onerror = (e) => { onState("error", e.error === "not-allowed" ? "The browser was not allowed to use the microphone." : `Speech input stopped: ${e.error}.`); };
    rec.onend = () => { rec = null; button.setAttribute("aria-pressed", "false"); onState("idle"); };
    rec.start();
    button.setAttribute("aria-pressed", "true");
    onState("listening");
  };
  button.hidden = false;
  button.addEventListener("click", () => (rec ? stop() : start()));
  return () => (rec ? stop() : start());
}

// Read text aloud; a second press stops it.
let speaking = null;
export function readAloud(text, button) {
  if (!canSpeak) return;
  if (speaking) {
    speechSynthesis.cancel();
    const was = speaking; speaking = null;
    if (was === button) return;
  }
  const plain = String(text).replace(/\*\*|`/g, "").replace(/https?:\/\/\S+/g, "a link");
  const say = new SpeechSynthesisUtterance(plain);
  say.lang = navigator.language || "en-US";
  say.onend = say.onerror = () => { if (speaking === button) { speaking = null; button.textContent = "Listen"; } };
  speaking = button;
  button.textContent = "Stop";
  speechSynthesis.speak(say);
}
