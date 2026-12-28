// SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
// SPDX-License-Identifier: Apache-2.0

// The colour scheme of the page: the system's, or the one picked with the
// buttons in the header (System, Light, Dark). A picked scheme is the
// `data-theme` attribute of <html>, which form.css reads, and is kept in the
// browser's localStorage; without storage (e.g., blocked), it lasts until
// the page is loaded again. A classic script, not a module: it runs in the
// head, before the page is painted, so that the page never shows in the
// other scheme first. Tested in `tests/js/theme.test.mjs`, and in a browser
// in `tests/test_prototype_e2e.py`.

(() => {
  // Other pages may share the origin (e.g., 127.0.0.1:8000): a name of its own
  const KEY = "ga4gh-io-schema-demo.color-scheme";
  const root = document.documentElement;
  let buttons = [];
  // Whether the last pick couldn't be stored: the page is ahead of the storage
  let unsaved = false;

  // Shows the page in a scheme; anything but light and dark is the system's
  function apply(scheme) {
    const picked = ["light", "dark"].includes(scheme) ? scheme : "system";
    if (picked === "system") delete root.dataset.theme;
    else root.dataset.theme = picked;
    for (const button of buttons) {
      button.setAttribute("aria-pressed", String(button.dataset.scheme === picked));
    }
  }

  // Applies the stored choice. Where storage is blocked, reading it throws:
  // the page stays as it is
  function applyStored() {
    let stored;
    try {
      stored = localStorage.getItem(KEY);
    } catch {
      return;
    }
    apply(stored);
  }

  function pick(scheme) {
    apply(scheme);
    unsaved = false;
    try {
      if (scheme === "system") localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, scheme);
    } catch {
      // Not remembered: storage is blocked or full
      unsaved = true;
    }
  }

  applyStored();

  // The page is parsed ("interactive"): before the modules of the page run,
  // which wait for their files
  document.addEventListener(
    "readystatechange",
    () => {
      buttons = [...document.querySelectorAll(".scheme [data-scheme]")];
      for (const button of buttons) {
        button.addEventListener("click", () => pick(button.dataset.scheme));
      }
      apply(root.dataset.theme);
    },
    { once: true },
  );

  // A choice made in another tab (`key` is null if the storage was cleared),
  // or on another page before going back to this one
  addEventListener("storage", (event) => {
    if (event.key === KEY || event.key === null) applyStored();
  });
  addEventListener("pageshow", (event) => {
    if (event.persisted && !unsaved) applyStored();
  });
})();
