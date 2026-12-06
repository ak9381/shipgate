// Legacy: used only by legacy/ScriptedPrototype.tsx, not by the app. The app is the web-view shell in App.tsx.
/** Labeled harness lines. Not a microphone, and not a live session. */

export const SCRIPTED = [
  { id: "hold", text: "Hold this." },
  { id: "hinglish-go", text: "theek hai, go kar do" },
  { id: "hinglish-hold", text: "ise hold karo" },
  { id: "swap", text: "swap karo lodash pe" },
  { id: "once", text: "allow once kar do" },
  { id: "barge", text: "ruk jao" },
  { id: "why", text: "The desk stopped it because the rollout looked wrong." },
] as const;

export function nextScriptedLine(index: number): { index: number; text: string } {
  const line = SCRIPTED[index % SCRIPTED.length];
  return { index: index + 1, text: line.text };
}
