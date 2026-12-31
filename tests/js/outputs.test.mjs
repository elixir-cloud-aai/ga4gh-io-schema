// SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
// SPDX-License-Identifier: Apache-2.0

// Tests the Outputs tab of the demo page without a browser: the logic
// (prototype/host/outputs.js: which viewer an output gets, which URLs are
// used, tables, limits) and the rendering (prototype/host/outputs-view.js),
// against stand-ins for the parts of the DOM and of `fetch` that it uses.
// The stand-ins have no way to parse HTML: text is all that can be set.
// tests/test_prototype_e2e.py tests the tab in a browser.

import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, test } from "node:test";

import { showOutputs } from "../../prototype/host/outputs-view.js";
import {
  LIMITS,
  entriesOf,
  fileOf,
  outputsOf,
  parseTable,
  problemOf,
  viewerOf,
  visibleName,
} from "../../prototype/host/outputs.js";

const PAGE = "http://127.0.0.1:8000/?tool=t&version=1&type=SMK#outputs";
const FILE = "http://127.0.0.1:8000/api/outputs/file";
const POLICY = "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'";

/** The picked workflow: its ids in the schema, and in URLs of the host. */
const WORKFLOW = { trs_tool_id: "t", trs_version_id: "1", descriptor_type: "SMK" };
const IDS = { tool: "t", version: "1", type: "SMK" };
/** The URL of a mock file on the host. */
const urlOf = (path, ids = IDS) => `${FILE}?${new URLSearchParams({ ...ids, path })}`;
/** The URL that a frame or an image loads, with the limits of its viewer. */
const shownOf = (path, viewer) =>
  `${urlOf(path)}&max_bytes=${LIMITS.bytes[viewer]}${viewer === "image" ? `&max_pixels=${LIMITS.pixels}` : ""}`;

/** The schema of a file reference with a viewer. */
const file = (widget, more = {}) => ({
  type: "string",
  "x-ga4gh-file": { kind: "file" },
  ...(widget && { "x-ga4gh-ui-widget": widget }),
  ...more,
});

/** An IO schema with outputs. */
const io = (properties, more = {}) => ({
  "x-ga4gh-workflow": WORKFLOW,
  properties: { outputs: { properties } },
  ...more,
});

describe("viewer", () => {
  test("follows the hint of a file reference", () => {
    assert.equal(viewerOf(file("table-viewer")), "table");
    assert.equal(viewerOf(file("html-viewer")), "html");
    assert.equal(viewerOf(file("custom:image-viewer")), "image");
  });

  test("is a download without a hint, or with one that isn't known", () => {
    for (const widget of [undefined, "pdf-viewer", "custom:other", "slider", "constructor", 1]) {
      assert.equal(viewerOf(file(widget)), "download");
    }
  });

  test("is only for files", () => {
    assert.equal(viewerOf({ type: "string", "x-ga4gh-ui-widget": "html-viewer" }), "none");
    const directory = { "x-ga4gh-file": { kind: "directory" }, "x-ga4gh-ui-widget": "html-viewer" };
    assert.equal(viewerOf(directory), "directory");
    assert.equal(viewerOf(true), "none");
    assert.equal(viewerOf(undefined), "none");
  });
});

describe("URLs", () => {
  test("of files on the host are shown and downloaded through it", () => {
    const found = fileOf(urlOf("results/a b.csv"), PAGE, WORKFLOW);
    assert.equal(found.name, "a b.csv");
    assert.equal(found.url, urlOf("results/a b.csv"));
    assert.equal(found.download, `${urlOf("results/a b.csv")}&download=1`);
  });

  test("with another scheme or place are refused", () => {
    for (const url of [
      "javascript:alert(1)//127.0.0.1:8000/api/outputs/file?tool=t&version=1&type=SMK&path=x",
      "data:text/html,<script>alert(1)</script>",
      "blob:http://127.0.0.1:8000/x",
      "file:///etc/passwd",
      "s3://bucket/x",
      "ftp://127.0.0.1:8000/api/outputs/file?tool=t&version=1&type=SMK&path=x",
      "https://evil.example/api/outputs/file?tool=t&version=1&type=SMK&path=x",
      "http://127.0.0.1:8001/api/outputs/file?tool=t&version=1&type=SMK&path=x",
      "http://127.0.0.1:8000@evil.example/api/outputs/file?tool=t&version=1&type=SMK&path=x",
      "http://user:pw@127.0.0.1:8000/api/outputs/file?tool=t&version=1&type=SMK&path=x",
      "http://127.0.0.1:8000/api/outputs/file/../../schema?tool=t&version=1&type=SMK&path=x",
      "http://127.0.0.1:8000/api/schema?tool=t&version=1&type=SMK&path=x",
      FILE,
      "//evil.example/x",
      "/api/outputs/file?tool=t&version=1&type=SMK&path=x",
      "",
      1,
      null,
    ]) {
      assert.equal(fileOf(url, PAGE, WORKFLOW), null, String(url));
    }
  });

  test("of another workflow, or of none, are refused", () => {
    for (const ids of [{ tool: "u" }, { version: "2" }, { type: "NFL" }, { tool: "" }]) {
      assert.equal(fileOf(urlOf("x", { ...IDS, ...ids }), PAGE, WORKFLOW), null);
    }
    assert.equal(fileOf(`${FILE}?path=x`, PAGE, WORKFLOW), null);
    assert.equal(fileOf(urlOf("x"), PAGE, undefined), null);
  });

  test("are built anew, without what else the URI has", () => {
    const uri = `${urlOf("a")}&tool=other&path=b&download=1&max_bytes=1#x`;
    assert.equal(fileOf(uri, PAGE, WORKFLOW).url, urlOf("a"));
  });

  test("have the scheme of the page, behind a proxy that adds TLS", () => {
    const page = "https://localhost:8443/";
    const found = fileOf(urlOf("a").replace("127.0.0.1:8000", "localhost:8443"), page, WORKFLOW);
    assert.equal(new URL(found.url).origin, "https://localhost:8443");
    assert.equal(new URL(found.download).origin, "https://localhost:8443");
    assert.equal(fileOf(urlOf("a"), page, WORKFLOW), null);
  });

  test("have names that don't pose as others", () => {
    assert.equal(fileOf(urlOf("x/gpj.\u202Efdp.exe"), PAGE, WORKFLOW).name, "gpj.\uFFFDfdp.exe");
    assert.equal(visibleName("a\u2066b\u200Fc\nd"), "a\uFFFDb\uFFFDc\uFFFDd");
    assert.equal(visibleName("Größe 試料.csv"), "Größe 試料.csv");
  });
});

describe("outputs", () => {
  test("come in the order of the schema, those that it lacks last", () => {
    const schema = io({ b: file("html-viewer", { title: "B", description: "It" }), a: {}, c: {} });
    const found = outputsOf(schema, { x: 1, a: "text", b: urlOf("b") });
    assert.deepEqual(
      found.map(({ title, description }) => [title, description]),
      [["B", "It"], ["a", ""], ["x", ""]],
    );
  });

  test("have a title and a description only if these are text", () => {
    const [output] = outputsOf(io({ a: { title: {}, description: [1] } }), { a: 1 });
    assert.deepEqual([output.title, output.description], ["a", ""]);
  });

  test("have one entry per file of a list, with the viewer of items", () => {
    const schema = { type: "array", items: file("table-viewer") };
    assert.deepEqual(entriesOf({}, schema, ["u1", "u2"]), [
      { label: "1", value: "u1", viewer: "table" },
      { label: "2", value: "u2", viewer: "table" },
    ]);
  });

  test("have one entry per sample, with the viewer of additionalProperties", () => {
    const schema = {
      type: "object",
      properties: { all: file("html-viewer") },
      additionalProperties: { type: "array", items: file("custom:image-viewer") },
    };
    assert.deepEqual(entriesOf({}, schema, { all: "u", constructor: ["v"] }), [
      { label: "all", value: "u", viewer: "html" },
      { label: "constructor / 1", value: "v", viewer: "image" },
    ]);
  });

  test("follow local references", () => {
    const root = { $defs: { plot: file("custom:image-viewer") } };
    const schema = { type: "array", items: { $ref: "#/$defs/plot" } };
    assert.equal(entriesOf(root, schema, ["u"])[0].viewer, "image");
  });

  test("keep values that aren't files, and those that don't fit the schema", () => {
    assert.deepEqual(entriesOf({}, { type: "integer" }, 7), [{ label: "", value: 7, viewer: "none" }]);
    assert.deepEqual(entriesOf({}, file(), [null]), [{ label: "1", value: null, viewer: "none" }]);
  });
});

describe("empty lists and objects", () => {
  test("keep their place in an output", () => {
    const schema = { additionalProperties: { items: file() } };
    assert.deepEqual(entriesOf({}, schema, { S1: [], S2: ["u"], S3: {} }), [
      { label: "S1", value: [], viewer: "empty" },
      { label: "S2 / 1", value: "u", viewer: "download" },
      { label: "S3", value: {}, viewer: "empty" },
    ]);
    assert.deepEqual(entriesOf({}, schema, {}), [{ label: "", value: {}, viewer: "empty" }]);
  });
});

describe("large outputs", () => {
  test("are read only as far as they are shown", () => {
    let read = 0;
    const count = { get: (list, key) => ((read += /^\d+$/.test(String(key)) ? 1 : 0), list[key]) };
    const long = new Proxy(Array(10 ** 6).fill("u"), count);
    assert.equal(entriesOf({}, { items: { items: file() } }, [long, long]).length, LIMITS.entries + 1);
    assert.ok(read <= LIMITS.entries + 1, String(read));
    const keyed = Object.fromEntries(Array.from({ length: 1000 }, (_, i) => [`s${i}`, [[]]]));
    assert.equal(entriesOf({}, {}, keyed).length, LIMITS.entries + 1);
  });
});

describe("tables", () => {
  const parse = (text, separator = ",") => parseTable(text, separator, 3, 4);

  test("have a header and rows, quoted cells and any line ends", () => {
    assert.deepEqual(parse('a,"b"\r\n"1,\n""x""",2\n3,\n'), {
      header: ["a", "b"],
      rows: [['1,\n"x"', "2"], ["3", ""]],
      moreRows: false,
      moreColumns: false,
    });
  });

  test("separated by tabs have no quotes", () => {
    const { header, rows } = parse('a\tb\n"1\t2,3"', "\t");
    assert.deepEqual([header, rows], [["a", "b"], [['"1', '2,3"']]]);
  });

  test("keep markup as it is", () => {
    const cell = "<img src=x onerror=alert(1)>";
    assert.deepEqual(parse(`${cell}\n${cell}`).rows, [[cell]]);
  });

  test("stop at the limits", () => {
    const { rows, header, moreRows, moreColumns } = parse("a,b,c,d,e\n1\n2\n3\n4\n5\n");
    assert.deepEqual(header, ["a", "b", "c", "d"]);
    assert.deepEqual(rows, [["1", "", "", ""], ["2", "", "", ""], ["3", "", "", ""]]);
    assert.ok(moreRows && moreColumns);
    assert.equal(parse("a\n1\n2\n3\n").moreRows, false);
  });

  test("can be empty", () => {
    assert.deepEqual(parse("").header, []);
    assert.deepEqual(parse("a,b\n").rows, []);
  });
});

/** Response headers, by default those of a small report. */
const headers = (more = {}) =>
  new Headers({
    "Content-Type": "text/html; charset=utf-8",
    "Content-Length": "10",
    "Content-Security-Policy": POLICY,
    ...more,
  });

describe("answers of the host", () => {
  test("need the content type of the viewer", () => {
    for (const [viewer, type] of [
      ["html", "text/html; charset=utf-8"],
      ["table", "text/csv; charset=utf-8"],
      ["table", "text/tab-separated-values"],
      ["image", "image/png"],
      ["image", "Image/JPEG"],
    ]) {
      assert.equal(problemOf(viewer, headers({ "Content-Type": type })), null, type);
    }
    for (const [viewer, type] of [
      ["image", "image/svg+xml"],
      ["image", "text/html"],
      ["image", "application/octet-stream"],
      ["image", ""],
      ["table", "text/html"],
      ["html", "image/svg+xml"],
    ]) {
      assert.match(problemOf(viewer, headers({ "Content-Type": type })), /can't be shown/, type);
    }
  });

  test("need a size within the limit", () => {
    const at = (size) => problemOf("html", headers({ "Content-Length": String(size) }));
    assert.equal(at(LIMITS.bytes.html), null);
    assert.match(at(LIMITS.bytes.html + 1), /larger than/);
    assert.match(at(""), /size/);
    const unsized = headers();
    unsized.delete("Content-Length");
    assert.match(problemOf("html", unsized), /size/);
  });

  test("need the sandbox policy for a report", () => {
    for (const policy of ["default-src 'self'", "sandbox", "default-src 'none'"]) {
      assert.match(problemOf("html", headers({ "Content-Security-Policy": policy })), /sandbox/);
    }
  });
});

/** A stand-in for an element: attributes, text and children, no HTML. */
class Node {
  constructor(tag) {
    this.tag = tag;
    this.attributes = {};
    this.children = [];
    this.listeners = {};
    this.textContent = "";
  }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }
  removeAttribute(name) {
    delete this.attributes[name];
  }
  addEventListener(type, listener) {
    this.listeners[type] = listener;
  }
  append(...nodes) {
    this.children.push(...nodes);
  }
  replaceChildren(...nodes) {
    this.children = nodes;
  }
  /** All elements below this one with a tag. */
  all(tag) {
    return this.children.flatMap((c) => [...(c.tag === tag ? [c] : []), ...c.all(tag)]);
  }
  /** All texts, this element's first. */
  get text() {
    return [this.textContent, ...this.children.map((c) => c.text)].filter(Boolean).join("\n");
  }
}

const ATTACK = "<script>alert(1)</script><img src=x onerror=alert(2)>";

describe("rendering", () => {
  const before = {};
  const requests = [];
  let answers;
  beforeEach(() => {
    requests.length = 0;
    answers = {};
    before.document = globalThis.document;
    before.fetch = globalThis.fetch;
    before.location = globalThis.location;
    globalThis.document = { createElement: (tag) => new Node(tag) };
    globalThis.location = new URL(PAGE);
    globalThis.fetch = async (url, options = {}) => {
      requests.push([url, options.method ?? "GET"]);
      const path = url.startsWith("api/outputs?") ? "object" : new URL(url).searchParams.get("path");
      if (!(path in answers)) return new Response("{}", { status: 404 });
      const [body, type] = answers[path];
      return new Response(options.method === "HEAD" ? null : body, {
        headers: headers({ "Content-Type": type, "Content-Length": String(body.length) }),
      });
    };
  });
  afterEach(() => Object.assign(globalThis, before));

  /** Render outputs, with the files that the host answers with. */
  async function render(properties, outputs, files = {}) {
    answers = { object: [JSON.stringify({ schema: io(properties), mock_outputs: outputs }), "application/json"], ...files };
    const container = new Node("div");
    await showOutputs(container, "?tool=t");
    return container;
  }

  test("sets titles, descriptions, names and cells as text", async () => {
    const page = await render(
      { t: file("table-viewer", { title: ATTACK, description: ATTACK }) },
      { t: urlOf(`x/${ATTACK.replaceAll("/", "")}`) },
      { [`x/${ATTACK.replaceAll("/", "")}`]: [`${ATTACK}\n${ATTACK}\n`, "text/csv"] },
    );
    assert.equal(page.all("h2")[0].textContent, ATTACK);
    assert.equal(page.all("p")[0].textContent, ATTACK);
    assert.equal(page.all("th")[0].textContent, ATTACK);
    assert.equal(page.all("td")[0].textContent, ATTACK);
    assert.ok(page.all("a")[0].textContent.includes("<img src=x"));
    assert.deepEqual([page.all("script"), page.all("img")], [[], []]);
  });

  test("shows a report only in a frame without permissions", async () => {
    const page = await render(
      { r: file("html-viewer", { title: "Report" }) },
      { r: urlOf("r.html") },
      { "r.html": ["<p>x", "text/html"] },
    );
    const [frame] = page.all("iframe");
    assert.equal(frame.attributes.sandbox, "");
    // Set before the URL, so that nothing loads without it
    assert.ok(
      Object.keys(frame.attributes).indexOf("sandbox") < Object.keys(frame.attributes).indexOf("src"),
    );
    assert.equal(frame.attributes.src, shownOf("r.html", "html"));
    assert.equal(frame.attributes.title, "Report");
    // The page itself never reads the markup
    assert.deepEqual(requests.at(-1), [urlOf("r.html"), "HEAD"]);
  });

  test("shows images by their content type, others as downloads", async () => {
    const page = await render(
      { p: { items: file("custom:image-viewer", {}) } },
      { p: [urlOf("a.png"), urlOf("b.svg")] },
      { "a.png": ["x", "image/png"], "b.svg": ["<svg/>", "image/svg+xml"] },
    );
    assert.deepEqual(page.all("img").map((i) => i.attributes.src), [shownOf("a.png", "image")]);
    assert.match(page.text, /can't be shown/);
    assert.equal(page.all("a").length, 2);
    // A broken image is a note
    const [image] = page.all("img");
    image.listeners.error();
    assert.deepEqual(page.all("img"), []);
    assert.match(page.text, /isn't a valid image, or has more than 25 million pixels/);
  });

  test("offers files without a viewer only through the host", async () => {
    const page = await render({ l: file() }, { l: urlOf("l.txt") });
    const [link] = page.all("a");
    assert.equal(link.attributes.href, `${urlOf("l.txt")}&download=1`);
    // Nothing is fetched but the object
    assert.equal(requests.length, 1);
  });

  test("splits a TSV file at tabs only", async () => {
    const page = await render(
      { t: file("table-viewer") },
      { t: urlOf("t.tsv") },
      { "t.tsv": ['a\tb\n"x,y"\t1\n', "text/tab-separated-values; charset=utf-8"] },
    );
    assert.deepEqual(page.all("td").map((cell) => cell.textContent), ['"x,y"', "1"]);
  });

  test("offers a download if a file can't be fetched", async () => {
    const answer = globalThis.fetch;
    globalThis.fetch = async (url, options) => {
      if (url.startsWith("api/outputs?")) return answer(url, options);
      throw new TypeError("connection lost");
    };
    const page = await render({ t: file("table-viewer") }, { t: urlOf("t.csv") });
    assert.match(page.text, /connection lost/);
    assert.equal(page.all("a").length, 1);
  });

  test("names directories, without a link, and empty lists", async () => {
    const directory = { type: "string", "x-ga4gh-file": { kind: "directory" } };
    const page = await render({ d: directory, l: { items: file() } }, { d: urlOf("results"), l: [] });
    assert.match(page.text, /path=results/);
    assert.match(page.text, /directory/);
    assert.match(page.text, /\(empty\)/);
    assert.deepEqual(page.all("a"), []);
  });

  test("shows names of samples that don't pose as others", async () => {
    const page = await render({ s: { additionalProperties: file() } }, { s: { "a\u202Eb": urlOf("x") } });
    assert.equal(page.all("h3")[0].textContent, "a\uFFFDb");
  });

  test("neither fetches nor links URLs off the allow-list", async () => {
    const page = await render(
      { a: file("html-viewer"), b: file(), c: file("custom:image-viewer") },
      { a: "javascript:alert(1)", b: "https://evil.example/x", c: "data:image/png;base64,x" },
    );
    assert.equal(requests.length, 1);
    for (const tag of ["a", "iframe", "img"]) assert.deepEqual(page.all(tag), []);
    assert.match(page.text, /javascript:alert\(1\)/);
  });

  test("says what the limits leave out", async () => {
    const lines = "x\n".repeat(LIMITS.rows + 2);
    const page = await render(
      { t: file("table-viewer"), many: { items: file() } },
      { t: urlOf("t.csv"), many: Array(LIMITS.entries + 1).fill(urlOf("m")) },
      { "t.csv": [lines, "text/csv"] },
    );
    assert.equal(page.all("td").length, LIMITS.rows);
    assert.match(page.text, new RegExp(`first ${LIMITS.rows} rows`));
    assert.equal(page.all("a").length, 1 + LIMITS.entries);
    assert.match(page.text, new RegExp(`first ${LIMITS.entries} values`));
  });

  test("shows a limited number of outputs", async () => {
    const outputs = Object.fromEntries(Array.from({ length: LIMITS.outputs + 1 }, (_, i) => [`o${i}`, i]));
    const page = await render({}, outputs);
    assert.equal(page.all("section").length, LIMITS.outputs);
    assert.match(page.text, new RegExp(`first ${LIMITS.outputs} outputs`));
  });

  test("follows the schema that came with the outputs, references included", async () => {
    const schema = io({ t: { $ref: "#/$defs/t" } }, { $defs: { t: file(undefined, { title: "New" }) } });
    answers.object = [JSON.stringify({ schema, mock_outputs: { t: urlOf("t") } }), "application/json"];
    const page = new Node("div");
    await showOutputs(page, "?tool=t");
    assert.equal(page.all("h2")[0].textContent, "New");
    assert.equal(page.all("a").length, 1);
    assert.equal(requests.length, 1);
  });

  test("gives up on a host that doesn't answer", async (context) => {
    // Every deadline has passed already; an answer never comes
    context.mock.method(AbortSignal, "timeout", () => AbortSignal.abort(new Error("timed out")));
    const stall = (url, { signal }) =>
      new Promise((_, reject) => (signal.aborted ? reject(signal.reason) : undefined));
    const answer = globalThis.fetch;
    context.after(() => (globalThis.fetch = answer));
    globalThis.fetch = stall;
    const page = new Node("div");
    await showOutputs(page, "?tool=t");
    assert.match(page.text, /can't be shown: Error: timed out/);
    globalThis.fetch = (url, options) => (url.startsWith("api/") ? answer(url, options) : stall(url, options));
    const lost = await render({ t: file("table-viewer") }, { t: urlOf("t") });
    assert.match(lost.text, /can't be shown: Error: timed out/);
    assert.equal(lost.all("a").length, 1);
  });

  test("shows other values as text, and cuts long ones", async () => {
    const page = await render({ n: { type: "integer" } }, { n: 7, s: "x".repeat(LIMITS.text + 1) });
    assert.match(page.text, /^7$/m);
    assert.match(page.text, /x…$/m);
  });

  test("says why there is nothing to show", async () => {
    assert.match((await render({}, null)).text, /no mock outputs/);
    assert.match((await render({}, {})).text, /lists no outputs/);
    const lost = await render({ t: file("table-viewer") }, { t: urlOf("lost") });
    assert.match(lost.text, /status 404/);
    assert.equal(lost.all("a").length, 1);
    const page = new Node("div");
    answers.object = [JSON.stringify({ errors: [{ message: ATTACK }] }), "application/json"];
    await showOutputs(page, "?tool=t");
    assert.ok(page.text.includes(ATTACK));
    globalThis.fetch = async () => {
      throw new TypeError("offline");
    };
    await showOutputs(page, "?tool=t");
    assert.match(page.text, /offline/);
  });
});
