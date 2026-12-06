// Legacy: used only by legacy/ScriptedPrototype.tsx and checks/localListen.check.ts, not by the app. The app is the web-view shell in App.tsx.
/** Browser speech recognition for the Expo web view.

Chrome's webkitSpeechRecognition can send audio to that browser's own recogniser.
That is not Gemini and not a paid Ship Gate call. This file was not run on a phone,
and auto-start was not verified in a browser. The Listen button does not depend on auto-start.
*/

type ResultEvent = { results: ArrayLike<ArrayLike<{ transcript: string }>> };

type Recognition = {
  lang: string;
  onresult: ((event: ResultEvent) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};

export function listenOnce(
  onText: (text: string) => void,
  host: {
    SpeechRecognition?: new () => Recognition;
    webkitSpeechRecognition?: new () => Recognition;
  } = globalThis as {
    SpeechRecognition?: new () => Recognition;
    webkitSpeechRecognition?: new () => Recognition;
  },
): { listening: boolean; note: string; stop: () => void } {
  const Ctor = host.SpeechRecognition || host.webkitSpeechRecognition;
  if (!Ctor) {
    return {
      listening: false,
      note: "This browser has no speech recognition. Nothing will be released from a guess. Not a live Gemini session.",
      stop: () => undefined,
    };
  }
  const recognition = new Ctor();
  recognition.lang = "en-IN";
  recognition.onresult = (event) => {
    const last = event.results[event.results.length - 1];
    const text = last?.[0]?.transcript?.trim() ?? "";
    if (text) onText(text);
  };
  recognition.onerror = () => undefined;
  try {
    recognition.start();
  } catch {
    return {
      listening: false,
      note: "Speech recognition did not start. Nothing will be released. Not a live Gemini session.",
      stop: () => undefined,
    };
  }
  return {
    listening: true,
    note: "Listening in this browser. Not a live Gemini session. Not a phone microphone test.",
    stop: () => recognition.stop(),
  };
}
