// SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
// SPDX-License-Identifier: Apache-2.0

// The logic of the Outputs tab, without the DOM: which viewer each output
// gets by the hints of the IO schema, which URLs may be fetched and linked,
// which answers of the host a viewer takes, and how a table is read.
// `outputs-view.js` renders the outputs; `tests/js/outputs.test.mjs` tests
// both with Node.js. The rules are those of "Rendering schemas and outputs"
// in docs/security.md; see docs/adoption/form.md for the scope.

import { resolve } from "./form.js";

/** What the tab shows at most; the notes and the docs name these limits. */
export const LIMITS = {
  /** Outputs of a workflow. */
  outputs: 50,
  /** Files (or other values) of one output. */
  entries: 20,
  /** Rows of a table, without its header. */
  rows: 100,
  /** Columns of a table. */
  columns: 50,
  /** Characters of a value that isn't a file. */
  text: 1000,
  /** Size of a file, in bytes, by viewer. */
  bytes: { table: 1024 ** 2, html: 5 * 1024 ** 2, image: 5 * 1024 ** 2 },
  /** Pixels of an image: browsers need 4 bytes for each, whatever the size of
   * the file. */
  pixels: 25_000_000,
  /** Time for an answer of the host, which may ask the TRS first, in ms. */
  wait: 60_000,
};

/** Schemes of URLs that are fetched or linked. */
const SCHEMES = ["http:", "https:"];
/** Where the host serves files (form_host.py), with safe headers, and the
 * query that names the workflow there, by the keys of `x-ga4gh-workflow`. */
const FILE_PATH = "/api/outputs/file";
const IDS = { tool: "trs_tool_id", version: "trs_version_id", type: "descriptor_type" };
/** Viewers by the value of `x-ga4gh-ui-widget`. */
const VIEWERS = new Map([
  ["table-viewer", "table"],
  ["html-viewer", "html"],
  ["custom:image-viewer", "image"],
]);
/** Content types that each viewer takes: no SVG, which can hold scripts. */
const TYPES = {
  table: ["text/csv", "text/tab-separated-values"],
  html: ["text/html"],
  image: ["image/png", "image/jpeg"],
};

/**
 * Choose how a value is shown, by its schema.
 *
 * @param {*} schema The schema of the value, with references resolved.
 * @returns {string} The viewer of a file (`table`, `html` or `image`),
 *   `download` for a file without one that is known here, `directory`, or
 *   `none` for anything else.
 */
export function viewerOf(schema) {
  const kind = schema?.["x-ga4gh-file"]?.kind;
  if (kind === "directory") return "directory";
  if (kind !== "file") return "none";
  return VIEWERS.get(schema["x-ga4gh-ui-widget"]) ?? "download";
}

/**
 * Replace the characters of a name that would hide what it is: controls, and
 * those that change the direction of the text (`gpj.exe` for `exe.jpg`).
 *
 * @param {string} name The name of a file or a sample.
 * @returns {string} The name, with U+FFFD for these characters.
 */
export function visibleName(name) {
  return name.replace(/[\p{Cc}\u061C\u200E\u200F\u202A-\u202E\u2066-\u2069]/gu, "\uFFFD");
}

/**
 * Get the URLs of a file, if the page may use its URI: only those with a
 * scheme on the allow-list that name a file of the workflow on the host,
 * which serves files sandboxed and as attachments. All others are neither
 * fetched nor linked. The URLs are built anew, on the origin of the page: the
 * host doesn't know if a proxy in front of it adds TLS.
 *
 * @param {*} uri The value of a file reference.
 * @param {string} page The URL of the page.
 * @param {object} [workflow] The `x-ga4gh-workflow` of the IO schema.
 * @returns {{url: string, download: string, name: string}|null} The URL that
 *   shows the file, the one that downloads it, and its name.
 */
export function fileOf(uri, page, workflow) {
  if (typeof uri !== "string" || !URL.canParse(uri)) return null;
  const url = new URL(uri);
  const path = url.searchParams.get("path");
  const ids = Object.entries(IDS).map(([name, key]) => [name, workflow?.[key]]);
  if (
    !SCHEMES.includes(url.protocol) ||
    url.host !== new URL(page).host ||
    url.username !== "" ||
    url.password !== "" ||
    url.pathname !== FILE_PATH ||
    ids.some(([name, id]) => typeof id !== "string" || url.searchParams.get(name) !== id) ||
    !path
  ) {
    return null;
  }
  const file = new URL(FILE_PATH, page);
  file.search = new URLSearchParams([...ids, ["path", path]]);
  return { url: file.href, download: `${file.href}&download=1`, name: visibleName(path.split("/").at(-1)) };
}

/**
 * Get the URL of a file for a frame or an image, which the browser loads
 * itself: the host refuses a file over the limits of the viewer, also if it
 * has changed since its headers were checked.
 *
 * @param {{url: string}} file The file (see `fileOf`).
 * @param {string} viewer The viewer (`html` or `image`).
 * @returns {string} The URL.
 */
export function limitedUrl(file, viewer) {
  const url = `${file.url}&max_bytes=${LIMITS.bytes[viewer]}`;
  return viewer === "image" ? `${url}&max_pixels=${LIMITS.pixels}` : url;
}

/**
 * Describe the outputs of a normalised outputs object.
 *
 * @param {object} root The IO schema.
 * @param {object} outputs The normalised outputs object.
 * @returns {Array<object>} For each output, in the order of the schema, up
 *   to one more than `LIMITS.outputs`: `title`, `description` and `entries`
 *   (see `entriesOf`).
 */
export function outputsOf(root, outputs) {
  const schemas = root.properties?.outputs?.properties ?? {};
  const declared = Object.keys(schemas).filter((name) => Object.hasOwn(outputs, name));
  const others = Object.keys(outputs).filter((name) => !Object.hasOwn(schemas, name));
  return [...declared, ...others].slice(0, LIMITS.outputs + 1).map((name) => {
    const schema = Object.hasOwn(schemas, name) ? resolve(root, schemas[name]) : undefined;
    return {
      title: typeof schema?.title === "string" ? schema.title : name,
      description: typeof schema?.description === "string" ? schema.description : "",
      entries: entriesOf(root, schema, outputs[name]),
    };
  });
}

/**
 * List the single values of an output: one per file of a list, or of files
 * keyed by sample, at any depth, up to one more than `LIMITS.entries`: the
 * rest isn't read.
 *
 * @param {object} root The IO schema.
 * @param {*} schema The schema of the value.
 * @param {*} value The value.
 * @returns {Array<{label: string, value: *, viewer: string}>} Each value with
 *   its place in the output (`S1 / 2`, empty for the output itself) and its
 *   viewer (see `viewerOf`); `empty` for a list or an object without values.
 */
export function entriesOf(root, schema, value) {
  const entries = [];
  const visit = (subschema, item, path) => {
    const shape = resolve(root, subschema);
    const add = (viewer) => entries.push({ label: visibleName(path.join(" / ")), value: item, viewer });
    if (item === null || typeof item !== "object") {
      add(viewerOf(shape));
      return;
    }
    let empty = true;
    // Not Object.entries(), which would copy a long list first
    for (const key in item) {
      if (entries.length > LIMITS.entries) return;
      empty = false;
      if (Array.isArray(item)) {
        visit(shape?.prefixItems?.[key] ?? shape?.items, item[key], [...path, String(Number(key) + 1)]);
      } else {
        const members = shape?.properties ?? {};
        const member = Object.hasOwn(members, key) ? members[key] : shape?.additionalProperties;
        visit(member, item[key], [...path, key]);
      }
    }
    if (empty) add("empty");
  };
  visit(schema, value, []);
  return entries;
}

/**
 * Check the headers of a file before a viewer gets it.
 *
 * @param {string} viewer The viewer (`table`, `html` or `image`).
 * @param {Headers} headers The headers of the answer.
 * @returns {string|null} Why the file can't be shown, or `null` if it can.
 */
export function problemOf(viewer, headers) {
  const type = mediaTypeOf(headers);
  if (!TYPES[viewer].includes(type)) {
    return `A file of type ${type || "unknown"} can't be shown here.`;
  }
  const size = headers.get("Content-Length");
  if (!/^\d+$/.test(size ?? "")) return "The size of the file is unknown.";
  const limit = LIMITS.bytes[viewer];
  if (Number(size) > limit) {
    return `The file is larger than ${limit / 1024 ** 2} MiB, the most that is shown here.`;
  }
  if (viewer === "html") {
    // The policy of the document itself, next to the sandbox of the frame
    const policy = (headers.get("Content-Security-Policy") ?? "").split(";").map((part) => part.trim());
    if (!policy.includes("sandbox") || !policy.includes("default-src 'none'")) {
      return "The host sent the report without its sandbox policy.";
    }
  }
  return null;
}

/**
 * Get the media type of an answer.
 *
 * @param {Headers} headers The headers of the answer.
 * @returns {string} The type, in lower case and without parameters.
 */
export function mediaTypeOf(headers) {
  return (headers.get("Content-Type") ?? "").split(";")[0].trim().toLowerCase();
}

/**
 * Read the start of a table. The first record is the header.
 *
 * @param {string} text The content of the file.
 * @param {string} separator `,` for CSV (RFC 4180), or a tab for TSV, which
 *   has no quotes.
 * @param {number} [maxRows] Rows to read, without the header.
 * @param {number} [maxColumns] Columns to keep.
 * @returns {object} `header` and `rows`, all with the same number of cells,
 *   and whether there are more (`moreRows`, `moreColumns`).
 */
export function parseTable(text, separator, maxRows = LIMITS.rows, maxColumns = LIMITS.columns) {
  const records = [];
  let record = [];
  let cell = "";
  let quoted = false;
  // One record more than shown, to know whether there are more
  for (let at = 0; at < text.length && records.length < maxRows + 2; at += 1) {
    const char = text[at];
    if (quoted) {
      if (char !== '"') cell += char;
      else if (text[at + 1] === '"') cell += text[(at += 1)];
      else quoted = false;
    } else if (char === '"' && separator === "," && cell === "") {
      quoted = true;
    } else if (char === separator) {
      record.push(cell);
      cell = "";
    } else if (char === "\n" || (char === "\r" && text[at + 1] === "\n")) {
      if (char === "\r") at += 1;
      records.push([...record, cell]);
      record = [];
      cell = "";
    } else {
      cell += char;
    }
  }
  // The last line may have no line end
  if (cell !== "" || record.length > 0) records.push([...record, cell]);
  const width = Math.max(0, ...records.map((cells) => cells.length));
  const columns = Math.min(width, maxColumns);
  const [header = [], ...rows] = records.map((cells) =>
    Array.from({ length: columns }, (_, index) => cells[index] ?? ""),
  );
  return {
    header,
    rows: rows.slice(0, maxRows),
    moreRows: rows.length > maxRows,
    moreColumns: width > maxColumns,
  };
}
