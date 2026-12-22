// Talk to Genie and hear the answer, with the speech tools built into the browser. Twiggy only gets the words.
//
// The microphone is on only after a press, and never while Genie is speaking.
import { h } from "./dom.js";
import { genie } from "./genie.js";

const byId = (id) => document.getElementById(id);
const Recognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
const speaker = window.speechSynthesis;
const mic = byId("mic");
const box = byId("message");
const note = byId("voicenote");
const caption = byId("caption");
const tongue = byId("tongue");
const answers = byId("answers");
const REVIEW_MS = 2500;

const PROBLEMS = {
  "not-allowed": "Genie can’t use the microphone. Allow it in the browser’s site settings, or type instead.",
  "audio-capture": "No microphone found. Type instead.",
  "no-speech": "I didn’t hear anything. Press the microphone and try again.",
  aborted: "",
};
const NO_SPEECH_SERVICE = "This browser can’t turn speech into text. Type instead, or open this page in Chrome or Safari.";

let ear = null;
let review = 0;
let queue = [];

function tell(text, stop, mood) {
  note.replaceChildren(...(mood ? [genie(mood)] : []), h("span", { class: "words" }, text), ...(stop ? [" ", h("button", { type: "button", class: "link", onclick: stop }, "Stop")] : []));
  note.hidden = !text;
}

export function hush() {
  clearTimeout(review);
  review = 0;
  queue = [];
  speaker?.cancel();
  ear?.abort();
  ear = null;
  mic.setAttribute("aria-pressed", "false");
  tell("");
  caption.hidden = true;
}

// The sentence being spoken, with the word being spoken lit up. Voices that don't report their words
// still get the sentence. The full answer is in the chat, so screen readers skip this.
function follow(speech) {
  const words = speech.text.split(/(\s+)/).map((word) => (word.trim() ? h("span", {}, word) : word));
  speech.addEventListener("start", () => {
    caption.replaceChildren(...words);
    caption.hidden = false;
  });
  speech.addEventListener("boundary", ({ name, charIndex }) => {
    if (name === "sentence") return;
    let end = 0;
    for (const word of words) {
      end += (word.textContent ?? word).length;
      if (typeof word === "string") continue;
      word.classList.toggle("now", charIndex < end && charIndex >= end - word.textContent.length);
    }
  });
}

export function say(sentences) {
  if (!speaker || !answers.checked || !sentences.length) return;
  const voices = speaker.getVoices();
  const speaks = (language) => voices.find((voice) => voice.lang.replace("_", "-").startsWith(language));
  if (tongue.value === "hi-IN" && voices.length && !speaks("hi")) {
    tell("This device has no Hindi voice, so the answer is only on the screen.");
    return;
  }
  // Kept in a list because Chrome drops the end event of an utterance nothing else holds.
  queue = sentences.map((sentence) => {
    const language = /[\u0900-\u097f]/.test(sentence) ? "hi-IN" : tongue.value;
    const speech = new SpeechSynthesisUtterance(sentence);
    speech.lang = language;
    speech.voice = speaks(language) ?? speaks(language.slice(0, 2)) ?? null;
    follow(speech);
    return speech;
  });
  const spoken = queue;
  const over = () => { if (queue === spoken) hush(); };
  spoken.at(-1).addEventListener("end", over);
  spoken.forEach((speech) => {
    speech.addEventListener("error", over);
    speaker.speak(speech);
  });
  tell("Answering aloud.", hush, "happy");
}

function listen(onWords, mustReview) {
  hush();
  // Safari only lets a page speak later if it first did so during a press.
  if (answers.checked) speaker?.speak(new SpeechSynthesisUtterance(""));
  let words = "";
  let complete = false;
  let problem;
  const mine = ear = new Recognition();
  ear.lang = tongue.value;
  ear.interimResults = true;
  ear.addEventListener("result", ({ results }) => {
    words = [...results].map((result) => result[0].transcript.trim()).join(" ");
    complete = [...results].every((result) => result.isFinal);
    box.value = words;
  });
  ear.addEventListener("error", ({ error }) => { problem = PROBLEMS[error] ?? NO_SPEECH_SERVICE; });
  ear.addEventListener("end", () => {
    if (ear !== mine) return;
    ear = null;
    mic.setAttribute("aria-pressed", "false");
    if (problem !== undefined) tell(problem);
    else if (!words) tell(PROBLEMS["no-speech"]);
    else if (!complete) tell("Check the words, then press Send.");
    else if (mustReview()) {
      // With a bill on the screen the next words can spend money, so there is time to take them back.
      tell(`Sending “${words}”.`, hush, "ask");
      note.append(h("span", { class: "countdown" }));
      review = setTimeout(() => { hush(); onWords(words); }, REVIEW_MS);
    } else {
      tell("");
      onWords(words);
    }
  });
  mic.setAttribute("aria-pressed", "true");
  byId("voice").hidden = false;
  tell("Listening. Your browser’s speech service (Google’s in Chrome) writes it down. Twiggy gets only the text.", undefined, "listen");
  ear.start();
}

export function setUpVoice(onWords, mustReview) {
  if (!Recognition) return;
  mic.hidden = false;
  if (navigator.language.startsWith("hi")) tongue.value = "hi-IN";
  speaker?.getVoices();
  mic.addEventListener("click", () => (ear ? ear.stop() : listen(onWords, mustReview)));
  // Typing takes over: nothing spoken is sent, and Genie stops talking.
  box.addEventListener("input", hush);
  tongue.addEventListener("change", hush);
  answers.addEventListener("change", hush);
  window.addEventListener("pagehide", hush);
}
