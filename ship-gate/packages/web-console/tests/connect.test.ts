/* Run: npm test. The home page's GitHub link field: the same parsing as scripts/shipgate_connect.parse_repo,
   and the exact commands it shows. */
import assert from "node:assert/strict";
import { test } from "node:test";
import { installCommand, linkConnectCommand, parseRepoLink } from "../src/setupApi.ts";

test("valid GitHub links give owner/name", () => {
  for (const text of [
    "https://github.com/ak9381/chai-shop",
    "https://github.com/ak9381/chai-shop/",
    "https://github.com/ak9381/chai-shop.git",
    "https://www.github.com/ak9381/chai-shop",
    "github.com/ak9381/chai-shop",
    "ak9381/chai-shop",
    "  ak9381/chai-shop  ",
    "git@github.com:ak9381/chai-shop.git",
    "HTTPS://GitHub.com/ak9381/chai-shop",
  ]) {
    assert.equal(parseRepoLink(text), "ak9381/chai-shop", text);
  }
});

test("anything else is refused", () => {
  for (const text of [
    "",
    "owner/repo;rm -rf ~",
    "owner/repo;rm",
    "../x",
    "owner/..",
    "owner/.",
    "https://github.com/owner/repo/tree/main",
    "https://github.com/owner",
    "https://gitlab.com/owner/repo",
    "https://github.com.evil.example/owner/repo",
    "owner/repo$(id)",
    "-owner/repo",
    "owner/<b>x</b>",
  ]) {
    assert.equal(parseRepoLink(text), null, text);
  }
});

test("the commands use this gate's origin and the parsed repo only", () => {
  assert.equal(installCommand("https://gate.example", "bash"), "curl -fsSL https://gate.example/install.sh | sh");
  assert.equal(installCommand("https://gate.example", "powershell"), "irm https://gate.example/install.ps1 | iex");
  assert.equal(linkConnectCommand("ak9381/chai-shop", false), "shipgate connect https://github.com/ak9381/chai-shop");
  assert.equal(linkConnectCommand("ak9381/chai-shop", true), "shipgate connect https://github.com/ak9381/chai-shop --trial");
});
