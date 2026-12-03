import assert from "node:assert/strict";

import { DEFAULT_BASE_URL, normalizeBase, parseIncomingLink, phoneUrl, staysInApp } from "../src/shellLinks.ts";

const base = DEFAULT_BASE_URL;

assert.equal(normalizeBase(undefined), DEFAULT_BASE_URL);
assert.equal(normalizeBase("https://example.test/"), "https://example.test");
assert.equal(normalizeBase("javascript:alert(1)"), DEFAULT_BASE_URL);
assert.equal(normalizeBase("https://example.test/path"), DEFAULT_BASE_URL);

assert.equal(phoneUrl(base), `${base}/phone`);
assert.equal(phoneUrl(base, "abc_123-x"), `${base}/phone?gate=abc_123-x`);
assert.equal(phoneUrl(base, "bad id&x=1"), `${base}/phone`);

assert.deepEqual(parseIncomingLink("shipgate://gate/abc123", base), { gateId: "abc123" });
assert.deepEqual(parseIncomingLink("shipgate://gate/abc123/", base), { gateId: "abc123" });
assert.deepEqual(parseIncomingLink("shipgate://phone", base), { gateId: null });
assert.equal(parseIncomingLink("shipgate://gate/", base), null);
assert.equal(parseIncomingLink("shipgate://gate/a%26b", base), null);
assert.deepEqual(parseIncomingLink(`${base}/phone?gate=g42`, base), { gateId: "g42" });
assert.deepEqual(parseIncomingLink(`${base}/phone`, base), { gateId: null });
assert.equal(parseIncomingLink("https://evil.test/phone?gate=g42", base), null);
assert.equal(parseIncomingLink(`${base}/admin?gate=g42`, base), null);
assert.equal(parseIncomingLink(null, base), null);

assert.equal(staysInApp(`${base}/phone?gate=1`, base), true);
assert.equal(staysInApp("https://evil.test/", base), false);

console.log("shellLinks ok");
