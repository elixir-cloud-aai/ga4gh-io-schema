// SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
// SPDX-License-Identifier: Apache-2.0

// Tests the logic of the form proof of concept (prototype/host/form.js),
// without a browser: the controls that inputs get, hidden inputs, and how
// the text of the controls becomes the values that the host turns into a
// WES run request (tests/test_form_host.py tests the host).

import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  cellForError,
  controlOf,
  describeFields,
  dropUntouched,
  fieldForError,
  formatValue,
  parseValue,
  pointerOf,
  resolve,
  setAt,
} from "../../prototype/host/form.js";
import { readJson } from "./helpers.mjs";

const DEMO = readJson(new URL("../../examples/demo/ga4gh-io.schema.json", import.meta.url));
const DEMO_VALUES = readJson(new URL("../../examples/demo/values.json", import.meta.url));

/**
 * Collect values as the form does: from the text of each control.
 *
 * @param {Array<object>} fields The fields.
 * @param {Map<string, *>} raw The text of the controls, by field name.
 * @returns {object} The values.
 */
function collect(fields, raw) {
  const values = {};
  const walk = (list) => {
    for (const field of list) {
      if (field.children) walk(field.children);
      else if (raw.has(field.name)) setAt(values, field.path, parseValue(field, raw.get(field.name)));
    }
  };
  walk(fields);
  return values;
}

describe("demo schema", () => {
  const fields = describeFields(DEMO, DEMO.properties.inputs);

  test("gets the controls of the demo docs", () => {
    assert.deepEqual(
      fields.map(({ name, label, control, required, hidden }) => ({ name, label, control, required, hidden })),
      [
        { name: "reads", label: "Aligned reads (BAM)", control: "file", required: true, hidden: false },
        { name: "min_mapq", label: "Minimum mapping quality", control: "slider", required: false, hidden: false },
        { name: "read_filter", label: "Read filter", control: "radio", required: false, hidden: false },
      ],
    );
  });

  test("prefills the defaults", () => {
    assert.deepEqual(
      fields.map((field) => formatValue(field, field.defaultValue)),
      ["", "0", "0"],
    );
  });

  test("turns the controls into the values of values.json", () => {
    const raw = new Map([
      ["reads", DEMO_VALUES.reads],
      ["min_mapq", "20"],
      ["read_filter", "1"],
    ]);
    assert.deepEqual(collect(fields, raw), DEMO_VALUES);
  });

  test("leaves unset inputs out, and keeps text that isn't a number", () => {
    const raw = new Map([
      ["reads", ""],
      ["min_mapq", "high"],
      ["read_filter", ""],
    ]);
    assert.deepEqual(collect(fields, raw), { min_mapq: "high" });
  });
});

describe("controls", () => {
  const cases = [
    [{ type: "string" }, "text"],
    [{ type: "string", "x-ga4gh-ui-widget": "textarea" }, "textarea"],
    [{ type: "string", "x-ga4gh-ui-widget": "color-picker" }, "color"],
    [{ type: "string", format: "date", "x-ga4gh-ui-widget": "date-picker" }, "date"],
    [{ type: "string", "x-ga4gh-ui-widget": "custom:other" }, "text"],
    [{ type: "string", "x-ga4gh-ui-widget": "slider" }, "text"],
    [{ type: "integer" }, "number"],
    [{ type: ["number", "null"], minimum: 0, maximum: 1, "x-ga4gh-ui-widget": "slider" }, "slider"],
    [{ type: "boolean" }, "boolean-select"],
    [{ type: "boolean", default: false, "x-ga4gh-ui-widget": "switch" }, "checkbox"],
    [{ type: "string", enum: ["a", "b"] }, "select"],
    [{ enum: [1, "a"], "x-ga4gh-ui-widget": "radio" }, "radio"],
    [{ type: "array", items: { type: "string" }, "x-ga4gh-ui-widget": "tags" }, "lines"],
    [{ type: "array", items: { type: "string", enum: ["x", "y"] } }, "multiselect"],
    [{ type: "array", items: { type: "object" } }, "json"],
    [{ type: "array" }, "json"],
    [{ type: "object", properties: { a: { type: "string" } } }, "object"],
    [{ type: "object" }, "json"],
    [{ type: "string", "x-ga4gh-file": { kind: "directory" } }, "file"],
    [{ anyOf: [{ type: "string", "x-ga4gh-file": { kind: "file" } }, { type: "string" }] }, "file"],
    [{ anyOf: [{ type: "integer" }, { type: "string" }] }, "json"],
  ];
  for (const [schema, control] of cases) {
    test(`${JSON.stringify(schema)} -> ${control}`, () => {
      assert.equal(controlOf(schema), control);
    });
  }
});

describe("values", () => {
  const field = (schema) => ({ control: controlOf(schema), schema });

  test("of each control", () => {
    assert.equal(parseValue(field({ type: "boolean", default: true }), true), true);
    assert.equal(parseValue(field({ type: "boolean" }), ""), undefined);
    assert.equal(parseValue(field({ type: "boolean" }), "false"), false);
    assert.equal(parseValue(field({ enum: [1, "a"] }), "0"), 1);
    assert.deepEqual(parseValue(field({ type: "array", items: { enum: ["x", "y"] } }), ["1"]), ["y"]);
    assert.equal(parseValue(field({ type: "array", items: { enum: ["x"] } }), []), undefined);
    assert.equal(parseValue(field({ type: "number" }), " 1.5 "), 1.5);
    assert.deepEqual(parseValue(field({ type: "array", items: { type: "string" } }), "a\n\n b \n"), ["a", "b"]);
    assert.deepEqual(parseValue(field({ type: "array", items: { type: "integer" } }), "1\n2"), [1, 2]);
    assert.equal(parseValue(field({ type: "array", items: { type: "string" } }), " \n"), undefined);
    assert.deepEqual(parseValue(field({ type: "object" }), '{"a": 1}'), { a: 1 });
    assert.equal(parseValue(field({ type: "object" }), "{"), "{");
    assert.equal(parseValue(field({ type: "object" }), ""), undefined);
    assert.equal(parseValue(field({ type: "string" }), "x"), "x");
  });

  test("format back into the controls", () => {
    assert.equal(formatValue(field({ type: "boolean" }), true), "true");
    assert.equal(formatValue(field({ type: "boolean" }), undefined), "");
    assert.equal(formatValue(field({ type: "boolean", default: true }), true), true);
    assert.equal(formatValue(field({ enum: ["a"] }), "z"), "");
    assert.deepEqual(formatValue(field({ type: "array", items: { enum: ["x", "y"] } }), ["y"]), ["1"]);
    assert.equal(formatValue(field({ type: "array", items: { type: "string" } }), ["a", "b"]), "a\nb");
    assert.equal(formatValue(field({ type: "object" }), { a: 1 }), '{\n  "a": 1\n}');
    assert.equal(formatValue(field({ type: "object" }), undefined), "");
  });
});

describe("hidden inputs and nested objects", () => {
  const root = {
    $defs: { threads: { type: "integer", "x-ga4gh-hidden": true } },
    properties: {
      inputs: {
        type: "object",
        properties: {
          reference: { type: "string", "x-ga4gh-file": { kind: "file" }, "x-ga4gh-hidden": true },
          threads: { $ref: "#/$defs/threads", default: 4 },
          index: { type: "string", "x-ga4gh-hidden": true },
          options: {
            type: "object",
            default: { mode: "fast" },
            properties: { mode: { type: "string", "x-ga4gh-hidden": true } },
            required: ["mode"],
          },
        },
        required: ["reference", "threads"],
      },
    },
  };
  const fields = describeFields(root, root.properties.inputs);

  test("shows hidden inputs that users must set", () => {
    const hidden = Object.fromEntries(fields.map(({ name, hidden }) => [name, hidden]));
    assert.deepEqual(hidden, { reference: false, threads: true, index: true, options: false });
    // A default of the enclosing object gives `mode` a value
    assert.equal(fields[3].children[0].hidden, true);
    assert.equal(fields[3].children[0].defaultValue, "fast");
  });

  test("nests values and finds the field of an error", () => {
    const values = collect(fields, new Map([["mode", "slow"], ["threads", "2"]]));
    assert.deepEqual(values, { threads: 2, options: { mode: "slow" } });
    assert.equal(fieldForError(fields, "/options/mode").name, "mode");
    assert.equal(fieldForError(fields, "/options").name, "options");
    assert.equal(fieldForError(fields, "/threads").name, "threads");
    assert.equal(fieldForError(fields, ""), undefined);
    assert.equal(fieldForError(fields, "/thread"), undefined);
  });

  test("resolves local references only", () => {
    assert.deepEqual(resolve(root, { $ref: "#/$defs/threads", default: 4 }), {
      type: "integer",
      "x-ga4gh-hidden": true,
      default: 4,
    });
    const external = { $ref: "https://example.org/x.json" };
    assert.equal(resolve(root, external), external);
  });
});

describe("review cases", () => {
  test("follows references in items and unions", () => {
    const root = {
      $defs: { e: { type: "string", enum: ["x", "y"] }, file: { type: "string", "x-ga4gh-file": { kind: "file" } } },
      properties: {
        inputs: {
          properties: {
            picks: { type: "array", items: { $ref: "#/$defs/e" } },
            data: { anyOf: [{ $ref: "#/$defs/file" }, { type: "string" }] },
          },
        },
      },
    };
    const [picks, data] = describeFields(root, root.properties.inputs);
    assert.equal(picks.control, "multiselect");
    assert.deepEqual(parseValue(picks, ["1"]), ["y"]);
    assert.equal(data.control, "file");
  });

  test("keeps numbers that aren't JSON numbers as text", () => {
    const field = { control: "lines", schema: { type: "array", items: { type: "integer" } } };
    assert.deepEqual(parseValue(field, "0x10\n0b11\n-2e3"), ["0x10", "0b11", -2000]);
    assert.equal(parseValue({ control: "number", schema: {} }, "Infinity"), "Infinity");
    assert.equal(parseValue({ control: "number", schema: {} }, "1e400"), "1e400");
    assert.equal(parseValue({ control: "number", schema: {} }, ".5"), 0.5);
    assert.equal(parseValue({ control: "number", schema: {} }, "+1."), 1);
  });

  test("leaves out optional objects at their defaults", () => {
    const root = {
      properties: {
        inputs: {
          properties: {
            adv: {
              type: "object",
              properties: { flag: { type: "boolean", default: false }, name: { type: "string" } },
              required: ["name"],
            },
            req: { type: "object", properties: { flag: { type: "boolean", default: false } } },
          },
          required: ["req"],
        },
      },
    };
    const fields = describeFields(root, root.properties.inputs);
    const untouched = { adv: { flag: false }, req: { flag: false } };
    dropUntouched(fields, untouched);
    assert.deepEqual(untouched, { req: { flag: false } });
    const nested = {
      properties: {
        inputs: {
          properties: {
            adv: {
              type: "object",
              properties: {
                name: { type: "string" },
                inner: { type: "object", properties: { flag: { type: "boolean", default: false } } },
              },
              required: ["name", "inner"],
            },
          },
        },
      },
    };
    const deep = { adv: { inner: { flag: false } }, list: [1] };
    dropUntouched(describeFields(nested, nested.properties.inputs), deep);
    assert.deepEqual(deep, { list: [1] });
    const changed = { adv: { flag: true } };
    dropUntouched(fields, changed);
    assert.deepEqual(changed, { adv: { flag: true } });
  });
});

test("pointers escape special characters", () => {
  assert.equal(pointerOf(["a/b", "c~d", 0]), "/a~1b/c~0d/0");
});

describe("sample sheets", () => {
  const SHEET = readJson(
    new URL("../../examples/workflows/samplesheet-nextflow/ga4gh-io.schema.json", import.meta.url),
  );
  const [input] = describeFields(SHEET, SHEET.properties.inputs);

  /**
   * Describe a sample sheet with the given schema parts.
   *
   * @param {object} columns The `properties` of the rows.
   * @param {object} [file] Further members of `x-ga4gh-file`.
   * @param {object} [hint] Further keywords of the hint.
   * @returns {object} The field.
   */
  function sheet(columns, file = {}, hint = {}) {
    const root = {
      $defs: { n: { type: "integer" }, row: { type: "object", properties: { a: { type: "string" } } } },
      properties: {
        inputs: {
          properties: {
            sheet: {
              type: "string",
              "x-ga4gh-file": { kind: "file", mediaType: "text/csv", ...file },
              "x-ga4gh-tabular-schema": {
                type: "array",
                items: { type: "object", properties: columns },
                ...hint,
              },
            },
          },
        },
      },
    };
    return describeFields(root, root.properties.inputs)[0];
  }

  test("get one column per property, with the form's controls", () => {
    assert.equal(input.control, "file");
    assert.deepEqual(
      input.table.columns.map(({ name, label, control, required }) => ({ name, label, control, required })),
      [
        { name: "sample", label: "Sample", control: "text", required: true },
        { name: "fastq_1", label: "Reads 1", control: "file", required: true },
        { name: "fastq_2", label: "Reads 2", control: "file", required: false },
        { name: "strandedness", label: "Strandedness", control: "select", required: true },
      ],
    );
  });

  test("get compact controls in cells", () => {
    const { columns } = sheet({
      radio: { enum: ["a", "b"], "x-ga4gh-ui-widget": "radio" },
      slider: { type: "integer", minimum: 0, maximum: 9, "x-ga4gh-ui-widget": "slider" },
      colour: { type: "string", "x-ga4gh-ui-widget": "color-picker" },
      n: { $ref: "#/$defs/n" },
      flag: { type: "boolean" },
      on: { type: "boolean", default: true },
      day: { type: "string", format: "date" },
    }).table;
    assert.deepEqual(
      columns.map((column) => column.control),
      ["select", "number", "text", "number", "boolean-select", "boolean-select", "date"],
    );
  });

  test("turn the cells into typed rows, without empty cells", () => {
    const raw = [
      ["S1", "https://example.org/1.fq.gz", "", "0"],
      ["", "", "", ""],
      ["S2", "x", "y", "3"],
    ];
    assert.deepEqual(parseValue(input, raw), [
      { sample: "S1", fastq_1: "https://example.org/1.fq.gz", strandedness: "auto" },
      {},
      { sample: "S2", fastq_1: "x", fastq_2: "y", strandedness: "unstranded" },
    ]);
    assert.deepEqual(parseValue(input, []), []);
    // A URL stays a URL
    assert.equal(parseValue(input, "https://example.org/s.csv"), "https://example.org/s.csv");
    const typed = sheet({ n: { type: "integer" }, flag: { type: "boolean", default: false } });
    assert.deepEqual(parseValue(typed, [["2", "false"], ["two", "true"], ["3", ""]]), [
      { n: 2, flag: false },
      { n: "two", flag: true },
      { n: 3 },
    ]);
    // Prefilled with the default, but it can be emptied
    assert.equal(formatValue(typed.table.columns[1], false), "false");
  });

  test("keep columns with special names", () => {
    const columns = JSON.parse('{"__proto__": {"type": "string"}, "a/b": {"type": "string"}}');
    const field = sheet(columns);
    assert.equal(JSON.stringify(parseValue(field, [["x", "y"]])), '[{"__proto__":"x","a/b":"y"}]');
    assert.deepEqual(cellForError(field, "/sheet/0/a~1b"), { row: 0, column: 1 });
  });

  test("survive schemas that refer to themselves", () => {
    // A column that refers back to the sheet is a file reference as any other
    const [column] = sheet({ a: { $ref: "#/properties/inputs/properties/sheet" } }).table.columns;
    assert.equal(column.control, "file");
    assert.equal(column.table, undefined);
    const root = {
      $defs: { n: { type: "object", properties: { c: { $ref: "#/$defs/n" } } } },
      properties: {
        inputs: {
          properties: {
            sheet: {
              type: "string",
              "x-ga4gh-file": { kind: "file", mediaType: "text/csv" },
              "x-ga4gh-tabular-schema": {
                type: "array",
                items: { type: "object", properties: { c: { $ref: "#/$defs/n" } } },
              },
            },
          },
        },
      },
    };
    assert.equal(describeFields(root, root.properties.inputs)[0].table, undefined);
  });

  test("keep integers that a number can't hold as text", () => {
    const field = sheet({ i: { type: "integer" }, n: { type: "number" } });
    assert.deepEqual(parseValue(field, [["12345678901234567890", "1e20"], [" 9007199254740991 ", ""]]), [
      { i: "12345678901234567890", n: 1e20 },
      { i: 9007199254740991 },
    ]);
  });

  test("aren't offered if the input can't take the name of the file", () => {
    const root = (keywords) => ({
      properties: {
        s: {
          type: "string",
          "x-ga4gh-file": { kind: "file", mediaType: "text/csv" },
          "x-ga4gh-tabular-schema": {
            type: "array",
            items: { type: "object", properties: { a: { type: "string" } } },
          },
          ...keywords,
        },
      },
    });
    const table = (keywords) => describeFields({}, root(keywords))[0].table;
    assert.ok(table({ pattern: "^\\S+\\.csv$" }));
    assert.equal(table({ pattern: "^https://" }), undefined);
    assert.equal(table({ pattern: "(" }), undefined);
    assert.equal(table({ enum: ["https://example.org/a.csv"] }), undefined);
    assert.equal(table({ const: "https://example.org/a.csv" }), undefined);
    assert.ok(table({ minLength: 1, maxLength: 15 }));
    assert.equal(table({ minLength: 16 }), undefined);
    assert.equal(table({ maxLength: 14 }), undefined);
    // Keywords that may restrict the name further aren't evaluated
    const branch = { pattern: "^https://" };
    for (const keywords of [
      { allOf: [branch] },
      { anyOf: [branch] },
      { oneOf: [branch] },
      { not: branch },
      { if: {}, then: branch },
      { $dynamicRef: "#/$defs/x" },
    ]) {
      assert.equal(table(keywords), undefined, JSON.stringify(keywords));
    }
  });

  test("are offered only if the input takes the names of all sheets", () => {
    // The host numbers the files over all sheets, at any depth
    const schema = {
      type: "string",
      "x-ga4gh-file": { kind: "file", mediaType: "text/csv" },
      "x-ga4gh-tabular-schema": {
        type: "array",
        items: { type: "object", properties: { a: { type: "string" } } },
      },
    };
    const strict = { ...schema, pattern: "^samplesheet(-2)?\\.csv$" };
    const tsv = { ...schema, "x-ga4gh-file": { kind: "file", mediaType: "text/tab-separated-values" } };
    const nested = (properties) => ({ type: "object", properties });
    const two = describeFields({}, { properties: { strict, group: nested({ tsv }) } });
    assert.ok(two[0].table);
    assert.ok(two[1].children[0].table);
    const three = describeFields({}, { properties: { strict, group: nested({ tsv, schema }) } });
    assert.equal(three[0].table, undefined);
    assert.ok(three[1].children[0].table);
    assert.ok(three[1].children[1].table);
  });

  test("find the cell of an error", () => {
    assert.deepEqual(cellForError(input, "/input/0/sample"), { row: 0, column: 0 });
    assert.deepEqual(cellForError(input, "/input/12/strandedness"), { row: 12, column: 3 });
    // A row as a whole, or a member that is no column
    assert.deepEqual(cellForError(input, "/input/1"), { row: 1, column: -1 });
    assert.deepEqual(cellForError(input, "/input/1/other"), { row: 1, column: -1 });
    // The sheet as a whole, and inputs without a table
    assert.equal(cellForError(input, "/input"), undefined);
    assert.equal(cellForError({ ...input, table: undefined }, "/input/0/sample"), undefined);
  });

  test("are offered only where the profile says how to write them", () => {
    const text = { a: { type: "string" } };
    assert.ok(sheet(text).table);
    assert.ok(sheet(text, { mediaType: "text/tab-separated-values" }).table);
    const others = [
      sheet(text, { mediaType: "application/json" }),
      sheet(text, { mediaType: undefined }),
      sheet(text, { kind: "directory" }),
      sheet(text, { compression: "gzip" }),
      sheet(text, { schemes: ["https"] }),
      sheet({}),
      sheet({ "": { type: "string" } }),
      sheet(text, {}, { type: "object" }),
      sheet(text, {}, { items: { $ref: "#/$defs/row" } }),
      sheet(text, {}, { items: { type: "array" } }),
      sheet(text, {}, { items: undefined }),
      // Cells hold one value
      sheet({ list: { type: "array", items: { type: "string" } } }),
      sheet({ any: {} }),
    ];
    for (const field of others) assert.equal(field.table, undefined);
    const plain = describeFields({}, { properties: { f: { type: "string", "x-ga4gh-file": { kind: "file" } } } });
    assert.equal(plain[0].table, undefined);
  });
});
