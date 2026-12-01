import assert from "node:assert/strict";

import { listenOnce } from "../src/localListen.ts";

const missed: string[] = [];
const absent = listenOnce((text) => missed.push(text), {});
assert.equal(absent.listening, false);
assert.equal(missed.length, 0);

const heard: string[] = [];
const created: Array<{
  started: boolean;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  start: () => void;
}> = [];

class FakeRecognition {
  lang = "";
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null = null;
  onerror: (() => void) | null = null;
  onend: (() => void) | null = null;
  started = false;

  constructor() {
    created.push(this);
  }

  start(): void {
    this.started = true;
  }

  stop(): void {
    this.started = false;
  }
}

const present = listenOnce((text) => heard.push(text), { SpeechRecognition: FakeRecognition });
assert.equal(present.listening, true);
assert.equal(created.length, 1);
assert.equal(created[0].started, true);
created[0].onresult?.({ results: [[{ transcript: "hold this" }]] });
assert.deepEqual(heard, ["hold this"]);
console.log("listenOnce ok");
