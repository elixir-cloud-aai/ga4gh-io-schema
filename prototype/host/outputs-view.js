// SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
// SPDX-License-Identifier: Apache-2.0

// Renders the Outputs tab: the mock outputs of the picked workflow, each by
// the viewer that its schema asks for (outputs.js), or as a download. Schemas
// and files are untrusted: text is set as text, never as HTML, and a report
// is only shown in a frame without any permission. The host's policy
// (`default-src 'self'`) stays as it is, so the frame gets the URL of the
// file, with a policy of its own, and not `srcdoc`, which would inherit the
// page's policy and lose the styles and images of the report. A proof of
// concept (see docs/adoption/form.md).

import { LIMITS, fileOf, limitedUrl, mediaTypeOf, outputsOf, parseTable, problemOf } from "./outputs.js";

/**
 * Create an element with attributes and text.
 *
 * @param {string} tag The tag name.
 * @param {object} [attributes] Attributes to set, in this order.
 * @param {string} [text] Text content.
 * @returns {HTMLElement} The element.
 */
function element(tag, attributes = {}, text = undefined) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

/**
 * Create a note.
 *
 * @param {string} text The text.
 * @returns {HTMLElement} The note.
 */
const note = (text) => element("p", { class: "note" }, text);

/**
 * Show the mock outputs of a workflow.
 *
 * @param {HTMLElement} container The element to show them in.
 * @param {object} schema The IO schema, validated by the host.
 * @param {string} pick The query that picks the workflow.
 * @returns {Promise<void>} Settles when all outputs are shown; failures are
 *   shown, too.
 */
export async function showOutputs(container, schema, pick) {
  try {
    const signal = AbortSignal.timeout(LIMITS.wait);
    const body = await (await fetch(`api/outputs${pick}`, { signal })).json();
    if (body.errors) {
      container.replaceChildren(...body.errors.map((error) => note(error.message)));
    } else if (!body.mock_outputs) {
      container.replaceChildren(note("This workflow has no mock outputs."));
    } else {
      // The hints that came with the outputs: the schema may have been edited
      // since the page got it
      const current = { ...schema, properties: { ...schema.properties, outputs: body.outputs } };
      const outputs = outputsOf(current, body.mock_outputs);
      const workflow = schema["x-ga4gh-workflow"];
      const pending = [];
      container.replaceChildren(
        ...outputs.slice(0, LIMITS.outputs).map((output) => renderOutput(output, workflow, pending)),
      );
      if (outputs.length === 0) container.append(note("The run lists no outputs."));
      if (outputs.length > LIMITS.outputs) {
        container.append(note(`Only the first ${LIMITS.outputs} outputs are shown.`));
      }
      await Promise.all(pending);
    }
  } catch (error) {
    container.replaceChildren(note(`The outputs can't be shown: ${error}`));
  }
}

/**
 * Render an output: its title, its description and its values.
 *
 * @param {object} output The output (see `outputsOf`).
 * @param {object} [workflow] The `x-ga4gh-workflow` of the IO schema.
 * @param {Array<Promise<void>>} pending Gets the viewers that still load.
 * @returns {HTMLElement} The output.
 */
function renderOutput({ title, description, entries }, workflow, pending) {
  const section = element("section", { class: "card output" });
  section.append(element("h2", {}, title));
  if (description) section.append(element("p", { class: "description" }, description));
  for (const { label, value, viewer } of entries.slice(0, LIMITS.entries)) {
    if (label) section.append(element("h3", {}, label));
    const file = viewer === "directory" ? null : fileOf(value, location.href, workflow);
    if (file) section.append(...renderFile(file, viewer, label ? `${title}: ${label}` : title, pending));
    else section.append(...renderValue(value, viewer));
  }
  if (entries.length > LIMITS.entries) {
    section.append(note(`Only the first ${LIMITS.entries} values are shown.`));
  }
  return section;
}

/**
 * Render a value that isn't a file on the host, as text.
 *
 * @param {*} value The value.
 * @param {string} viewer Its viewer, or `none`, `empty` or `directory`.
 * @returns {Array<HTMLElement>} The elements.
 */
function renderValue(value, viewer) {
  if (viewer === "empty") return [note("(empty)")];
  const text = typeof value === "string" ? value : JSON.stringify(value);
  const cut = text.length > LIMITS.text ? `${text.slice(0, LIMITS.text)}…` : text;
  const shown = element("p", { class: "value" }, cut);
  if (viewer === "none") return [shown];
  if (viewer === "directory") return [shown, note("This is a directory: there is no viewer or download for it.")];
  return [shown, note("This file isn't on the host: it is neither shown nor linked.")];
}

/**
 * Render a file on the host: its viewer, if any, and a download link.
 *
 * @param {object} file The URLs and the name of the file (see `fileOf`).
 * @param {string} viewer The viewer.
 * @param {string} name What the file is, for screen readers.
 * @param {Array<Promise<void>>} pending Gets the viewer while it loads.
 * @returns {Array<HTMLElement>} The elements.
 */
function renderFile(file, viewer, name, pending) {
  const link = element("a", { class: "download", href: file.download, download: "" }, `Download ${file.name}`);
  if (!Object.hasOwn(RENDER, viewer)) {
    return [note("There is no viewer for this file here, only a download."), link];
  }
  const view = element("div", { class: "view" });
  view.append(note("Loading…"));
  pending.push(
    loadView(file, viewer, name, view).catch((error) => {
      view.replaceChildren(note(`The file can't be shown: ${error}`));
    }),
  );
  return [view, link];
}

/**
 * Check the answer of the host for a file, and show the file.
 *
 * @param {object} file The URLs and the name of the file.
 * @param {string} viewer The viewer.
 * @param {string} name What the file is, for screen readers.
 * @param {HTMLElement} view The element to show it in.
 * @returns {Promise<void>} Settles when the file is shown, or a note why not.
 */
async function loadView(file, viewer, name, view) {
  // Only tables are read by the page; browsers load the others themselves,
  // once the headers have been checked
  const method = viewer === "table" ? "GET" : "HEAD";
  const answer = await fetch(file.url, {
    method,
    redirect: "error",
    signal: AbortSignal.timeout(LIMITS.wait),
  });
  const problem = answer.ok
    ? problemOf(viewer, answer.headers)
    : `The host can't serve the file (status ${answer.status}).`;
  if (problem) {
    await answer.body?.cancel();
    view.replaceChildren(note(problem));
    return;
  }
  view.replaceChildren(...(await RENDER[viewer](file, name, answer, view)));
}

/** What each viewer shows for a file whose headers have been checked. */
const RENDER = {
  html: (file, name) => [
    // `sandbox` without tokens, before the URL: no scripts, forms, pop-ups or
    // navigation of the page, and an origin of its own
    element("iframe", { class: "report", sandbox: "", title: name, src: limitedUrl(file, "html") }),
  ],

  image: (file, name, answer, view) => {
    const image = element("img", { alt: name });
    image.addEventListener("error", () => view.replaceChildren(note("The file isn't a valid image.")));
    image.setAttribute("src", limitedUrl(file, "image"));
    return [image];
  },

  table: async (file, name, answer) => {
    const separator = mediaTypeOf(answer.headers) === "text/csv" ? "," : "\t";
    const { header, rows, moreRows, moreColumns } = parseTable(await answer.text(), separator);
    if (header.length === 0) return [note("The table is empty.")];
    const table = element("table", { "aria-label": name });
    const head = element("thead");
    const body = element("tbody");
    head.append(renderRow("th", header, { scope: "col" }));
    body.append(...rows.map((cells) => renderRow("td", cells)));
    table.append(head, body);
    // Focusable, so that the keys can scroll it
    const scroller = element("div", { class: "scroller", role: "region", "aria-label": name, tabindex: "0" });
    scroller.append(table);
    const limits = [
      moreRows && `the first ${LIMITS.rows} rows`,
      moreColumns && `the first ${LIMITS.columns} columns`,
    ].filter(Boolean);
    if (limits.length === 0) return [scroller];
    return [scroller, note(`Only ${limits.join(" and ")} are shown: download the file for all.`)];
  },
};

/**
 * Render a row of a table, each cell as text.
 *
 * @param {string} tag `th` or `td`.
 * @param {Array<string>} cells The cells.
 * @param {object} [attributes] Attributes of each cell.
 * @returns {HTMLElement} The row.
 */
function renderRow(tag, cells, attributes = {}) {
  const row = element("tr");
  row.append(...cells.map((cell) => element(tag, attributes, cell)));
  return row;
}
