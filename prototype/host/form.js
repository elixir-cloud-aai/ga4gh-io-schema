// SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
// SPDX-License-Identifier: Apache-2.0

// The logic of the form proof of concept, without the DOM: which control
// each input of an IO schema gets, and how the text of a control becomes a
// value. `io-schema-form.js` renders the fields; `tests/js/form.test.mjs`
// tests this module with Node.js. See docs/adoption/form.md for the scope.

/**
 * Resolve a local `$ref` (`#/...`) of a schema, merging the referring
 * schema's own keywords over the target's. Other references are left as
 * they are.
 *
 * @param {object} root The IO schema.
 * @param {*} schema A subschema.
 * @returns {*} The subschema with its local references resolved.
 */
export function resolve(root, schema) {
  let current = schema;
  for (let depth = 0; depth < 32; depth += 1) {
    const ref = current?.$ref;
    if (typeof ref !== "string" || !ref.startsWith("#")) return current;
    const target = ref
      .slice(1)
      .split("/")
      .slice(1)
      .map((part) => decodeURIComponent(part).replaceAll("~1", "/").replaceAll("~0", "~"))
      .reduce((node, part) => node?.[part], root);
    const { $ref: _ignored, ...rest } = current;
    current = { ...target, ...rest };
  }
  return current;
}

/**
 * The single type of a schema, ignoring `"null"` in a type array.
 *
 * @param {object} schema A subschema.
 * @returns {string|undefined} The type.
 */
function typeOf(schema) {
  const types = [schema.type].flat().filter((type) => type && type !== "null");
  return types.length === 1 ? types[0] : undefined;
}

/**
 * Choose the control of an input, by widget, then by type, `format` and
 * `enum`. Each type checks only its own widgets, so widgets that don't fit
 * the schema, or that the form doesn't know, are ignored. `json` is the
 * fallback: a text area for the value as JSON.
 *
 * @param {object} schema The input's schema, with references resolved.
 * @param {object} [root] The IO schema, for references in `anyOf`.
 * @returns {string} The control.
 */
export function controlOf(schema, root = {}) {
  const type = typeOf(schema);
  const widget = schema["x-ga4gh-ui-widget"];
  const file =
    schema["x-ga4gh-file"] !== undefined ||
    (schema.anyOf ?? []).some((branch) => resolve(root, branch)?.["x-ga4gh-file"] !== undefined);
  if (file) return "file";
  // `radio` and `dropdown` fit any type with `enum`
  if (Array.isArray(schema.enum)) return widget === "radio" ? "radio" : "select";
  switch (type) {
    case "boolean":
      return schema.default === undefined ? "boolean-select" : "checkbox";
    case "integer":
    case "number":
      return widget === "slider" ? "slider" : "number";
    case "string":
      if (widget === "textarea") return "textarea";
      if (widget === "color-picker") return "color";
      if (schema.format === "date") return "date";
      return "text";
    case "array": {
      const items = schema.items ?? {};
      if (Array.isArray(items.enum)) return "multiselect";
      if (["string", "number", "integer"].includes(typeOf(items))) return "lines";
      return "json";
    }
    case "object":
      return schema.properties ? "object" : "json";
    default:
      return "json";
  }
}

/** The media types that "Writing tabular files" of the profile covers. */
const TABULAR = ["text/csv", "text/tab-separated-values"];

/**
 * The controls of cells, by the control that the form would use: one line
 * where the form has more room, and no colour picker or checkbox, which can't
 * be empty.
 * Controls that aren't listed (lists, objects, JSON) don't fit a cell, which
 * holds one value.
 */
const CELL_CONTROLS = {
  "boolean-select": "boolean-select",
  checkbox: "boolean-select",
  color: "text",
  date: "date",
  file: "file",
  number: "number",
  radio: "select",
  select: "select",
  slider: "number",
  text: "text",
  textarea: "textarea",
};

/**
 * Describe the table that users can fill in instead of giving the URL of a
 * tabular file, from its `x-ga4gh-tabular-schema`: only for the hints and
 * files that "Writing tabular files" of the profile covers and that the host
 * can write (see `_sheet` in `form_host.py`), and only if every column has a
 * control for a cell (`describeFields` also checks the name of the file). The
 * columns are in the order of `JSON.parse`: as written in the schema, except for names
 * that are array indices, which authors should not use.
 *
 * @param {object} root The IO schema.
 * @param {object} schema The input's schema, with references resolved.
 * @returns {{columns: Array<object>}|undefined} The columns, described as
 *   fields, or `undefined` if there is no such table.
 */
function tableOf(root, schema) {
  const file = schema["x-ga4gh-file"];
  const hint = schema["x-ga4gh-tabular-schema"];
  if (file?.kind !== "file" || !TABULAR.includes(file.mediaType)) return undefined;
  // The file is attached by its relative path, which `schemes` rules out
  if (file.compression !== undefined || file.schemes !== undefined) return undefined;
  const items = hint?.items;
  if (hint?.type !== "array" || items?.type !== "object" || !items.properties) return undefined;
  const names = Object.keys(items.properties);
  if (!names.length || names.includes("")) return undefined;
  // One level only: columns have no columns, and schemas can refer to
  // themselves
  const columns = describeMembers(root, items).map((column) => ({
    ...column,
    control: CELL_CONTROLS[column.control],
  }));
  return columns.every((column) => column.control) ? { columns } : undefined;
}

/** Keywords that may reject the name of a file, and that the form doesn't evaluate. */
const UNCHECKED = ["enum", "const", "allOf", "anyOf", "oneOf", "not", "if", "$ref", "$dynamicRef"];

/**
 * Tell whether an input takes the names that the host gives to files. Users
 * couldn't correct an error of a name that they never see.
 *
 * @param {object} schema The input's schema, with references resolved.
 * @param {number} count The number of sheets of the form: the host numbers
 *   the files over all of them, in the order of the values.
 * @returns {boolean} Whether its keywords allow the names.
 */
function takesFileNames(schema, count) {
  if (UNCHECKED.some((keyword) => schema[keyword] !== undefined)) return false;
  const extension = schema["x-ga4gh-file"].mediaType === "text/csv" ? "csv" : "tsv";
  const names = Array.from(
    { length: count },
    (_, index) => `samplesheet${index ? `-${index + 1}` : ""}.${extension}`,
  );
  const { minLength = 0, maxLength = Infinity } = schema;
  if (names.some((name) => name.length < minLength || name.length > maxLength)) return false;
  if (schema.pattern === undefined) return true;
  try {
    const pattern = new RegExp(schema.pattern, "u");
    return names.every((name) => pattern.test(name));
  } catch {
    return false;
  }
}

/**
 * Describe the fields of an object schema, recursively: one field per
 * property, with the control, the label and whether it is hidden. A hidden
 * input that users must set (required, and no default gives it a value) is
 * shown, as the guide for portals requires. A tabular file that users can
 * fill in has a `table` (see `tableOf`).
 *
 * @param {object} root The IO schema.
 * @param {object} schema An object schema, e.g., `inputs`.
 * @param {Array<string>} path Location of the object in the values.
 * @param {object} [defaults] Default of the object, from an enclosing schema.
 * @returns {Array<object>} The fields.
 */
export function describeFields(root, schema, path = [], defaults = undefined) {
  const sheets = [];
  const describe = (...object) =>
    describeMembers(root, ...object).map((field) => {
      if (field.control === "object") {
        field.children = describe(field.schema, field.path, field.defaultValue);
      }
      if (field.control === "file") field.table = tableOf(root, field.schema);
      if (field.table) sheets.push(field);
      return field;
    });
  const fields = describe(schema, path, defaults);
  for (const field of sheets) {
    if (!takesFileNames(field.schema, sheets.length)) field.table = undefined;
  }
  return fields;
}

/**
 * Describe the fields of an object schema without what is nested in them.
 *
 * @param {object} root The IO schema.
 * @param {object} schema An object schema.
 * @param {Array<string>} [path] Location of the object in the values.
 * @param {object} [defaults] Default of the object, from an enclosing schema.
 * @returns {Array<object>} The fields, without `children` and `table`.
 */
function describeMembers(root, schema, path = [], defaults = undefined) {
  const object = resolve(root, schema);
  const required = new Set(object.required ?? []);
  const objectDefaults = object.default ?? defaults;
  return Object.entries(object.properties ?? {}).map(([name, property]) => {
    let resolved = resolve(root, property);
    if (resolved.items !== undefined) resolved = { ...resolved, items: resolve(root, resolved.items) };
    const defaultValue = resolved.default ?? objectDefaults?.[name];
    const isRequired = required.has(name);
    const control = controlOf(resolved, root);
    return {
      name,
      path: [...path, name],
      label: typeof resolved.title === "string" ? resolved.title : name,
      description: typeof resolved.description === "string" ? resolved.description : "",
      control,
      required: isRequired,
      hidden:
        resolved["x-ga4gh-hidden"] === true &&
        !(isRequired && defaultValue === undefined),
      defaultValue,
      schema: resolved,
    };
  });
}

/**
 * Turn the text of a control into a value. `undefined` means unset: the
 * input is left out of the values. Text that doesn't parse is kept as text,
 * so that validation reports it.
 *
 * @param {object} field The field.
 * @param {string|boolean|Array<string>|Array<Array<string>>} raw The
 *   control's value: text, the state of a checkbox, the indexes of the
 *   chosen options, or the values of the cells of a table, by row.
 * @returns {*} The value; the rows of a table as objects, without the
 *   columns whose cells are empty.
 */
export function parseValue(field, raw) {
  const { control, schema } = field;
  switch (control) {
    case "checkbox":
      return raw === true;
    case "boolean-select":
      return raw === "" ? undefined : raw === "true";
    case "select":
    case "radio":
      return raw === "" ? undefined : schema.enum[Number(raw)];
    case "multiselect":
      return raw.length ? raw.map((index) => schema.items.enum[Number(index)]) : undefined;
    case "number":
    case "slider":
      return raw.trim() === "" ? undefined : toNumber(raw.trim());
    case "lines": {
      const numeric = ["number", "integer"].includes(typeOf(schema.items ?? {}));
      const lines = raw
        .split("\n")
        .map((line) => line.trim())
        .filter((line) => line !== "");
      if (!lines.length) return undefined;
      return numeric ? lines.map(toNumber) : lines;
    }
    case "json":
      if (raw.trim() === "") return undefined;
      try {
        return JSON.parse(raw);
      } catch {
        return raw;
      }
    case "file":
      if (Array.isArray(raw)) return raw.map((cells) => parseRow(field.table.columns, cells));
      return raw === "" ? undefined : raw;
    default:
      return raw === "" ? undefined : raw;
  }
}

/**
 * Turn the cells of a row into an object.
 *
 * @param {Array<object>} columns The columns.
 * @param {Array<string>} cells The values of the controls, in the order of
 *   the columns.
 * @returns {object} The row, without the columns whose cells are empty.
 */
function parseRow(columns, cells) {
  const members = columns.map((column, index) => {
    const value = parseValue(column, cells[index]);
    // A rounded integer would be written to the file without an error: kept
    // as text, which validation reports
    const rounded =
      typeOf(column.schema) === "integer" && Number.isInteger(value) && !Number.isSafeInteger(value);
    return [column.name, rounded && column.control === "number" ? cells[index].trim() : value];
  });
  // `fromEntries` defines members, so that `__proto__` is a name as any other
  return Object.fromEntries(members.filter(([, value]) => value !== undefined));
}

/**
 * Turn the value of a field into the text of its control, e.g., to prefill
 * a default.
 *
 * @param {object} field The field.
 * @param {*} value The value.
 * @returns {string|boolean|Array<string>} Text, a checkbox state, or the
 *   indexes of the chosen options.
 */
export function formatValue(field, value) {
  const { control, schema } = field;
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  switch (control) {
    case "checkbox":
      return value === true;
    case "boolean-select":
      return value === undefined ? "" : String(value);
    case "select":
    case "radio": {
      const index = schema.enum.findIndex((option) => same(option, value));
      return index < 0 ? "" : String(index);
    }
    case "multiselect":
      return (value ?? []).map((item) =>
        String(schema.items.enum.findIndex((option) => same(option, item))),
      );
    case "lines":
      return (value ?? []).join("\n");
    case "json":
      return value === undefined ? "" : JSON.stringify(value, null, 2);
    default:
      return value === undefined ? "" : String(value);
  }
}

/**
 * Parse a number, or keep the text if it isn't one.
 *
 * @param {string} text The text.
 * @returns {number|string} The number, or the text.
 */
function toNumber(text) {
  // Decimal numbers only: Number() would also take, e.g., 0x10 and Infinity
  const number = /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/.test(text) ? Number(text) : NaN;
  return Number.isFinite(number) ? number : text;
}

/**
 * Leave out the optional objects whose members all have their defaults
 * (e.g., checkboxes, which always have a value), so that an optional object
 * that the user didn't touch isn't sent, and its required members don't
 * have to be set.
 *
 * @param {Array<object>} fields The fields of an object.
 * @param {object} values The values of the object; changed in place.
 * @returns {boolean} Whether all members of the object have their defaults.
 */
export function dropUntouched(fields, values) {
  let untouched = true;
  for (const [name, item] of Object.entries(values)) {
    const field = fields.find((candidate) => candidate.name === name);
    let same;
    if (field?.children && item !== null && typeof item === "object" && !Array.isArray(item)) {
      // Decided bottom-up: a required object at its defaults counts as such
      same = dropUntouched(field.children, item);
      if (same && !field.required) delete values[name];
    } else {
      same = JSON.stringify(item) === JSON.stringify(field?.defaultValue);
    }
    untouched &&= same;
  }
  return untouched;
}

/**
 * Set a value at a location in the values, creating the enclosing objects.
 *
 * @param {object} values The values.
 * @param {Array<string>} path The location.
 * @param {*} value The value; `undefined` leaves the values unchanged.
 */
export function setAt(values, path, value) {
  if (value === undefined) return;
  let node = values;
  for (const key of path.slice(0, -1)) {
    node[key] ??= {};
    node = node[key];
  }
  node[path.at(-1)] = value;
}

/**
 * Turn a location into a JSON Pointer (RFC 6901).
 *
 * @param {Array<string|number>} path The location.
 * @returns {string} The JSON Pointer.
 */
export function pointerOf(path) {
  return path.map((part) => `/${String(part).replaceAll("~", "~0").replaceAll("/", "~1")}`).join("");
}

/**
 * Find the field that shows an error: the field at the error's location,
 * or the nearest enclosing one (e.g., the list of an item that fails). An
 * error at the location of the values as a whole (e.g., a missing required
 * input) has no field.
 *
 * @param {Array<object>} fields The fields, at any depth.
 * @param {string} pointer Location of the error, as a JSON Pointer.
 * @returns {object|undefined} The field.
 */
export function fieldForError(fields, pointer) {
  let best;
  for (const field of fields) {
    const own = pointerOf(field.path);
    if (pointer === own || pointer.startsWith(`${own}/`)) {
      best = field;
      if (field.children) best = fieldForError(field.children, pointer) ?? field;
    }
  }
  return best;
}

/**
 * Find the cell of a table that shows an error.
 *
 * @param {object} field The field that shows the error (see `fieldForError`).
 * @param {string} pointer Location of the error, as a JSON Pointer.
 * @returns {{row: number, column: number}|undefined} The indexes of the row
 *   and the column (`-1` for an error of the row as a whole), or `undefined`
 *   if the error isn't in a row of a table.
 */
export function cellForError(field, pointer) {
  const own = `${pointerOf(field.path)}/`;
  if (!field.table || !pointer.startsWith(own)) return undefined;
  const [row, name] = pointer.slice(own.length).split("/");
  const column = field.table.columns.findIndex((candidate) => pointerOf([candidate.name]) === `/${name}`);
  return { row: Number(row), column };
}
