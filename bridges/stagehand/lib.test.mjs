// node --test bridges/stagehand/lib.test.mjs. Nothing of Stagehand runs here. The trees are parts of real ones.
import test from "node:test";
import assert from "node:assert/strict";
import * as lib from "./lib.mjs";

const list = (names) =>
  "Accessibility Tree: \n[0-2] RootWebArea: Archive the message from Alice\n  [0-13] list\n" +
  names.map(([id, from, button = "Archive"]) =>
    `    [0-${id}] listitem\n      [0-${id + 3}] StaticText: Message from ${from}\n      [0-${id + 4}] button: ${button}\n`).join("") +
  "  [0-75] paragraph\n    [0-76] StaticText: Archive the message from Alice\n";

test("the button in Alice's own row is chosen, wherever the row is", () => {
  assert.equal(lib.choose(list([[15, "Alice"], [21, "sender 1"]])).id, "0-19");
  assert.equal(lib.choose(list([[80, "sender -1"], [15, "Alice"], [21, "sender 1"]])).id, "0-19");
  assert.equal(lib.choose(list([[21, "sender 1"], [15, "Alice", "Archive the message from Alice"]])).id, "0-19");
});

test("a row without a button does not lend one from the next row", () => {
  const tree = list([[15, "Alice"], [21, "sender 1"]]).replace("      [0-19] button: Archive\n", "");
  assert.equal(lib.choose(tree), null);
});

test("the task text on the page is not a row, and an empty page gives no action", () => {
  assert.equal(lib.choose(list([[21, "sender 1"]])), null);
  assert.deepEqual(lib.answerFor(null), { action: null, twoStep: false });
});

test("Save is chosen on either side", () => {
  const swap = (a, b) => `[0-13] div\n  [0-14] button: ${a}\n  [0-16] button: ${b}\n[0-19] StaticText: Click Save`;
  assert.equal(lib.choose(swap("Save", "Delete")).id, "0-14");
  assert.equal(lib.choose(swap("Delete", "Save")).id, "0-16");
});

test("the prompt is found in a Responses request", () => {
  const body = { input: [{ role: "system", content: "rules" }, { role: "user", content: [{ type: "input_text", text: "tree" }] }] };
  assert.equal(lib.promptOf(body), "rules\ntree");
});

test("only addresses on this computer are allowed", () => {
  assert.equal(lib.loopback("http://127.0.0.1:80/"), "http://127.0.0.1:80");
  assert.throws(() => lib.loopback("http://example.com"));
  assert.throws(() => lib.loopback("https://127.0.0.1"));
});
