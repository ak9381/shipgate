import assert from "node:assert/strict";

import { bargeIn, loadMicrophone, relaySocketUrl } from "../src/deviceVoice.ts";

const url = relaySocketUrl("https://gate.example", "sess");
assert.equal(url, "wss://gate.example/ws/live/sess");
assert.equal(url.includes("GEMINI"), false);
assert.equal(url.includes("key="), false);

const missing = loadMicrophone();
assert.equal(missing.ready, false);

const ready = loadMicrophone({
  require(name: string) {
    assert.equal(name, "expo-audio");
    return { requestRecordingPermissionsAsync() { return { granted: true }; } };
  },
});
assert.equal(ready.ready, true);

const stopped = bargeIn({ playing: true, cancelled: false });
assert.equal(stopped.playing, false);
assert.equal(stopped.cancelled, true);
console.log("deviceVoice ok");
