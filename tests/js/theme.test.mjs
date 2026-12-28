// SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
// SPDX-License-Identifier: Apache-2.0

// Tests the colour scheme of the demo page (prototype/host/theme.js) without
// a browser: the stored choice, the fallback without storage, and the
// buttons. The script is a classic one (it runs before the page is painted,
// so it can't be a module) and runs here against stand-ins for the parts of
// the DOM that it uses. tests/test_prototype_e2e.py tests it in a browser.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, test } from "node:test";
import { runInNewContext } from "node:vm";

const SCRIPT = readFileSync(new URL("../../prototype/host/theme.js", import.meta.url), "utf-8");
const KEY = "ga4gh-io-schema-demo.color-scheme";

/** Return a stand-in for `localStorage` that holds the given items. */
function memory(items = {}) {
  const map = new Map(Object.entries(items));
  return {
    map,
    getItem: (key) => map.get(key) ?? null,
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: (key) => map.delete(key),
  };
}

/** A storage that the browser blocks: any use of `localStorage` throws. */
const BLOCKED = {
  get: () => {
    throw new Error("SecurityError");
  },
};

/** Return a stand-in for an event target, with one listener per type. */
function target() {
  const listeners = {};
  return {
    addEventListener: (type, listener) => {
      listeners[type] = listener;
    },
    fire: (type, event = {}) => listeners[type](event),
  };
}

/** Load the script in a page with the given `localStorage` property. */
function load(storage) {
  const root = { dataset: {} };
  const buttons = ["system", "light", "dark"].map((scheme) => ({
    ...target(),
    dataset: { scheme },
    attributes: {},
    setAttribute(name, value) {
      this.attributes[name] = value;
    },
  }));
  let parsed = false;
  const document = {
    ...target(),
    documentElement: root,
    // The buttons don't exist yet when the script runs, in the head
    querySelectorAll: () => (parsed ? buttons : []),
  };
  const window = target();
  const context = { document, addEventListener: window.addEventListener };
  Object.defineProperty(context, "localStorage", storage);
  runInNewContext(SCRIPT, context);
  const early = root.dataset.theme;
  parsed = true;
  document.fire("readystatechange");
  return {
    early,
    window,
    theme: () => root.dataset.theme,
    click: (scheme) => buttons.find((b) => b.dataset.scheme === scheme).fire("click"),
    pressed: () =>
      buttons.filter((b) => b.attributes["aria-pressed"] === "true").map((b) => b.dataset.scheme),
  };
}

describe("stored choice", () => {
  test("without one, the page follows the system", () => {
    const page = load({ value: memory() });
    assert.equal(page.theme(), undefined);
    assert.deepEqual(page.pressed(), ["system"]);
  });

  for (const scheme of ["light", "dark"]) {
    test(`${scheme} applies before the page is parsed`, () => {
      const page = load({ value: memory({ [KEY]: scheme }) });
      assert.equal(page.early, scheme);
      assert.deepEqual(page.pressed(), [scheme]);
    });
  }

  test("an unknown value counts as none", () => {
    for (const value of ["", "system", "Dark", "constructor"]) {
      const page = load({ value: memory({ [KEY]: value }) });
      assert.equal(page.theme(), undefined);
      assert.deepEqual(page.pressed(), ["system"]);
    }
  });
});

describe("buttons", () => {
  test("pick a scheme and remember it", () => {
    const storage = memory();
    const page = load({ value: storage });
    for (const scheme of ["dark", "light"]) {
      page.click(scheme);
      assert.equal(page.theme(), scheme);
      assert.deepEqual(page.pressed(), [scheme]);
      assert.equal(storage.map.get(KEY), scheme);
      assert.equal(load({ value: storage }).early, scheme);
    }
  });

  test("System goes back to the system and forgets the choice", () => {
    const storage = memory({ [KEY]: "dark" });
    const page = load({ value: storage });
    page.click("system");
    assert.equal(page.theme(), undefined);
    assert.deepEqual(page.pressed(), ["system"]);
    assert.equal(storage.map.size, 0);
  });
});

describe("without storage", () => {
  const full = memory();
  full.setItem = () => {
    throw new Error("QuotaExceededError");
  };
  for (const [name, storage] of [
    ["blocked", BLOCKED],
    ["missing", { value: undefined }],
    ["null", { value: null }],
    ["full", { value: full }],
  ]) {
    test(`${name}: follows the system, and the buttons work`, () => {
      const page = load(storage);
      assert.equal(page.theme(), undefined);
      for (const scheme of ["dark", "light", "system"]) {
        page.click(scheme);
        assert.equal(page.theme(), scheme === "system" ? undefined : scheme);
        assert.deepEqual(page.pressed(), [scheme]);
      }
    });
  }

  for (const [name, storage] of [
    ["blocked", BLOCKED],
    ["full", { value: full }],
  ]) {
    test(`${name}: a page from the back/forward cache keeps its choice`, () => {
      const page = load(storage);
      page.click("dark");
      page.window.fire("pageshow", { persisted: true });
      assert.equal(page.theme(), "dark");
    });
  }
});

describe("a choice made on another page", () => {
  test("applies to other open tabs", () => {
    const storage = memory();
    const page = load({ value: storage });
    storage.setItem(KEY, "dark");
    page.window.fire("storage", { key: "another" });
    assert.equal(page.theme(), undefined);
    page.window.fire("storage", { key: KEY });
    assert.equal(page.theme(), "dark");
    assert.deepEqual(page.pressed(), ["dark"]);
    // The whole storage was cleared
    storage.map.clear();
    page.window.fire("storage", { key: null });
    assert.equal(page.theme(), undefined);
  });

  test("applies to a page from the back/forward cache", () => {
    const storage = memory();
    const page = load({ value: storage });
    storage.setItem(KEY, "dark");
    page.window.fire("pageshow", { persisted: true });
    assert.equal(page.theme(), "dark");
  });
});
