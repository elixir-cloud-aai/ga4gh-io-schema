// SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
// SPDX-License-Identifier: Apache-2.0

// `<io-schema-form>`: renders the inputs of an IO schema as a form. Set
// `schema` to the IO schema; on submit, the element sends
// `io-schema-form-submit` with the values in `detail.values`. Show errors
// with `showErrors()`. A sample sheet can be filled in as a table; its value
// is then the array of its rows, which the host writes to a file. Text from the schema is set as text, never as HTML.
// A proof of concept (see docs/adoption/form.md).

import {
  cellForError,
  describeFields,
  dropUntouched,
  fieldForError,
  formatValue,
  parseValue,
  pointerOf,
  setAt,
} from "./form.js";

let nextId = 0;

/**
 * Create an element with attributes and text.
 *
 * @param {string} tag The tag name.
 * @param {object} [attributes] Attributes to set.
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
 * The label of a value of `enum`: strings as they are, others as JSON.
 *
 * @param {*} option The value.
 * @returns {string} The label.
 */
function optionLabel(option) {
  return typeof option === "string" ? option : JSON.stringify(option);
}

class IoSchemaForm extends HTMLElement {
  #fields = [];
  #controls = new Map();
  /** The rows of the tables, by field; see `#renderTable`. */
  #tables = new Map();

  /** @param {object} schema The IO schema, validated by the host. */
  set schema(schema) {
    this.#fields = describeFields(schema, schema.properties.inputs);
    this.#controls.clear();
    this.#tables.clear();
    const form = element("form", { novalidate: "" });
    form.append(...this.#renderGroup(this.#fields));
    form.append(element("p", { class: "form-error", role: "alert" }));
    form.append(element("button", { type: "submit" }, "Submit"));
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      this.dispatchEvent(
        new CustomEvent("io-schema-form-submit", { detail: { values: this.values } }),
      );
    });
    this.replaceChildren(form);
  }

  /** @returns {object} The values that the user has set. */
  get values() {
    const values = {};
    for (const [field, read] of this.#controls) setAt(values, field.path, parseValue(field, read()));
    dropUntouched(this.#fields, values);
    return values;
  }

  /**
   * Show errors next to their inputs (in a table, in their cells), or above
   * the button if no input matches; clears the errors shown before.
   *
   * @param {Array<{pointer: string, message: string}>} errors The errors.
   */
  showErrors(errors) {
    for (const node of this.querySelectorAll(".error")) node.textContent = "";
    for (const node of this.querySelectorAll("[aria-invalid]")) node.removeAttribute("aria-invalid");
    const general = this.querySelector(".form-error");
    general.textContent = "";
    for (const { pointer, message } of errors) {
      const field = fieldForError(this.#fields, pointer);
      const at = field && cellForError(field, pointer);
      const cell = at && this.#tables.get(field)?.[at.row]?.cells[at.column];
      const target = cell ? cell.error : field ? this.querySelector(`#${field.id}-error`) : general;
      // The location is named unless it is the field's or the cell's own
      let text = message;
      if (at && !cell) text = `Row ${at.row + 1}: ${message}`;
      else if (!cell && !(field && pointerOf(field.path) === pointer)) text = `${pointer || "/"}: ${message}`;
      cell?.control.setAttribute("aria-invalid", "true");
      target.textContent = [target.textContent, text]
        .filter(Boolean)
        .join("\n");
      // A hidden input with an error is shown
      for (let details = target.closest("details"); details; details = details.parentElement?.closest("details")) {
        details.open = true;
      }
    }
    // A wrong cell may be out of sight, as tables scroll sideways
    this.querySelector("[aria-invalid]")?.focus();
  }

  /**
   * Render a group of fields: the shown ones, then the hidden ones under
   * "Advanced".
   *
   * @param {Array<object>} fields The fields.
   * @returns {Array<HTMLElement>} The elements.
   */
  #renderGroup(fields) {
    const shown = fields.filter((field) => !field.hidden).map((field) => this.#renderField(field));
    const hidden = fields.filter((field) => field.hidden).map((field) => this.#renderField(field));
    if (!hidden.length) return shown;
    const details = element("details");
    details.append(element("summary", {}, "Advanced"), ...hidden);
    return [...shown, details];
  }

  /**
   * Render one field: its label, control, description and error.
   *
   * @param {object} field The field.
   * @returns {HTMLElement} The element.
   */
  #renderField(field) {
    nextId += 1;
    field.id = `io-field-${nextId}`;
    const wrapper = element(field.control === "object" ? "fieldset" : "div", { class: "field" });
    const label = `${field.label}${field.required ? " *" : ""}`;
    if (field.control === "object") {
      wrapper.append(element("legend", {}, label));
      if (field.description) wrapper.append(element("p", { class: "description" }, field.description));
      wrapper.append(element("p", { id: `${field.id}-error`, class: "error" }));
      wrapper.append(...this.#renderGroup(field.children));
      return wrapper;
    }
    wrapper.append(element("label", { for: field.id }, label));
    const { node, read } = this.#renderControl(field, field.id);
    if (field.table) wrapper.append(...this.#renderChoice(field, label, node, read));
    else {
      wrapper.append(node);
      this.#controls.set(field, read);
    }
    if (field.description) wrapper.append(element("p", { class: "description" }, field.description));
    wrapper.append(element("p", { id: `${field.id}-error`, class: "error", "aria-live": "polite" }));
    return wrapper;
  }

  /**
   * Render the two ways to give a tabular file: its URL, or its rows. Both
   * keep what was entered; the chosen one gives the value.
   *
   * @param {object} field The field, with a `table`.
   * @param {string} label The label of the field.
   * @param {HTMLElement} url The control for the URL.
   * @param {function(): string} readUrl Reads the URL.
   * @returns {Array<HTMLElement>} The elements.
   */
  #renderChoice(field, label, url, readUrl) {
    const choice = element("div", { class: "source", role: "radiogroup", "aria-label": `${label}: how to give it` });
    const table = this.#renderTable(field, label);
    table.hidden = true;
    const radios = ["Enter a URL", "Fill in a table"].map((text, index) => {
      const radio = element("input", { type: "radio", name: `${field.id}-source`, value: String(index) });
      radio.checked = index === 0;
      radio.addEventListener("change", () => {
        url.hidden = radios[1].checked;
        table.hidden = !radios[1].checked;
      });
      const option = element("label");
      option.append(radio, ` ${text}`);
      choice.append(option);
      return radio;
    });
    this.#controls.set(field, () =>
      radios[1].checked ? this.#tables.get(field).map((row) => row.cells.map((cell) => cell.read())) : readUrl(),
    );
    return [choice, url, table];
  }

  /**
   * Render the table of a tabular file, with one empty row: a column per
   * column of the file, and buttons to add and remove rows.
   *
   * @param {object} field The field, with a `table`.
   * @param {string} label The label of the field.
   * @returns {HTMLElement} The element.
   */
  #renderTable(field, label) {
    const { columns } = field.table;
    const rows = [];
    this.#tables.set(field, rows);
    const header = element("tr");
    header.append(element("th", { scope: "col" }, "Row"));
    columns.forEach((column, index) => {
      const cell = element("th", { scope: "col" });
      const title = `${column.label}${column.required ? " *" : ""}`;
      cell.append(element("span", { id: `${field.id}-column-${index}` }, title));
      if (column.description) {
        cell.append(element("p", { id: `${field.id}-column-${index}-help`, class: "description" }, column.description));
      }
      header.append(cell);
    });
    header.append(element("td"));
    const head = element("thead");
    head.append(header);
    const body = element("tbody");
    const table = element("table", { "aria-label": label });
    table.append(head, body);
    const scroller = element("div", { class: "scroller" });
    scroller.append(table);
    const add = element("button", { type: "button", class: "secondary" }, "Add row");
    const renumber = () => {
      rows.forEach((row, index) => {
        row.header.textContent = String(index + 1);
        row.header.setAttribute("aria-label", `Row ${index + 1}`);
        row.remove.setAttribute("aria-label", `Remove row ${index + 1}`);
      });
    };
    const append = () => {
      const row = this.#renderRow(field);
      row.remove.addEventListener("click", () => {
        const index = rows.indexOf(row);
        rows.splice(index, 1);
        row.node.remove();
        renumber();
        // The focus would be lost with the button
        (rows[index]?.remove ?? add).focus();
      });
      rows.push(row);
      body.append(row.node);
      renumber();
      return row;
    };
    add.addEventListener("click", () => append().cells[0].control.focus());
    append();
    const wrapper = element("div", { class: "sheet" });
    wrapper.append(scroller, add);
    return wrapper;
  }

  /**
   * Render a row of a table, prefilled with the defaults of the columns.
   *
   * @param {object} field The field, with a `table`.
   * @returns {{node: HTMLElement, header: HTMLElement, remove: HTMLElement,
   *   cells: Array<{control: HTMLElement, error: HTMLElement, read: function(): *}>}}
   *   The row, its header, its button and its cells.
   */
  #renderRow(field) {
    nextId += 1;
    const id = `${field.id}-row-${nextId}`;
    const node = element("tr");
    const header = element("th", { id, scope: "row" });
    node.append(header);
    const cells = field.table.columns.map((column, index) => {
      const cellId = `${id}-cell-${index}`;
      const { node: control, read } = this.#renderControl(column, cellId);
      const titleId = `${field.id}-column-${index}`;
      control.setAttribute("aria-labelledby", `${titleId} ${id}`);
      const help = column.description ? ` ${titleId}-help` : "";
      control.setAttribute("aria-describedby", `${cellId}-error${help}`);
      // Cells take URLs only, no paths
      if (column.control === "file") control.placeholder = control.placeholder.replace(" or path", "");
      const error = element("p", { id: `${cellId}-error`, class: "error", "aria-live": "polite" });
      const cell = element("td");
      cell.append(control, error);
      node.append(cell);
      return { control, error, read };
    });
    const remove = element("button", { type: "button", class: "secondary" }, "Remove");
    const last = element("td");
    last.append(remove);
    node.append(last);
    return { node, header, remove, cells };
  }

  /**
   * Render a control of a field, prefilled with its default.
   *
   * @param {object} field The field.
   * @param {string} id The id of the control.
   * @returns {{node: HTMLElement, read: function(): *}} The control, and how
   *   to read it.
   */
  #renderControl(field, id) {
    const { control, schema } = field;
    const initial = formatValue(field, field.defaultValue);
    const attributes = { id, name: field.name, "aria-describedby": `${id}-error` };
    let node;
    if (control === "select" || control === "boolean-select" || control === "multiselect") {
      node = element("select", control === "multiselect" ? { ...attributes, multiple: "" } : attributes);
      const options =
        control === "boolean-select" ? [true, false] : control === "select" ? schema.enum : schema.items.enum;
      if (control !== "multiselect") node.append(element("option", { value: "" }, ""));
      options.forEach((option, index) => {
        const value = control === "boolean-select" ? String(option) : String(index);
        const item = element("option", { value }, optionLabel(option));
        item.selected = [initial].flat().includes(value);
        node.append(item);
      });
      const read =
        control === "multiselect" ? () => [...node.selectedOptions].map((option) => option.value) : () => node.value;
      return { node, read };
    }
    if (control === "radio") {
      node = element("div", { id, role: "radiogroup" });
      schema.enum.forEach((option, index) => {
        const input = element("input", { type: "radio", name: id, value: String(index) });
        input.checked = initial === String(index);
        const label = element("label");
        label.append(input, ` ${optionLabel(option)}`);
        node.append(label);
      });
      return { node, read: () => node.querySelector("input:checked")?.value ?? "" };
    }
    if (control === "textarea" || control === "lines" || control === "json") {
      node = element("textarea", { ...attributes, rows: "3" });
      if (control === "lines") node.placeholder = "One value per line";
      if (control === "json") node.placeholder = "JSON";
    } else if (control === "checkbox") {
      node = element("input", { ...attributes, type: "checkbox" });
      node.checked = initial;
      return { node, read: () => node.checked };
    } else {
      // Numbers in text fields: a number field would report text that
      // isn't a number as empty, and the value would be left out
      const type = { date: "date", color: "color" }[control] ?? "text";
      node = element("input", { ...attributes, type });
      if (control === "number" || control === "slider") node.setAttribute("inputmode", "decimal");
      for (const bound of ["minimum", "maximum"]) {
        if (typeof schema[bound] === "number") node.setAttribute(bound.slice(0, 3), String(schema[bound]));
      }
      if (typeof schema.multipleOf === "number") node.setAttribute("step", String(schema.multipleOf));
      else if (control === "number" || control === "slider") {
        node.setAttribute("step", [schema.type].flat().includes("integer") ? "1" : "any");
      }
      if (control === "file") {
        const schemes = schema["x-ga4gh-file"]?.schemes;
        node.placeholder = schemes ? `${schemes.join(", ")} URL` : "URL or path";
      }
    }
    node.value = initial;
    if (control === "slider") {
      // A number field next to the slider shows its value, and also takes
      // values that the slider can't produce, so that validation sees them
      const range = element("input", { type: "range", "aria-hidden": "true", tabindex: "-1" });
      for (const name of ["min", "max", "step"]) {
        if (node.hasAttribute(name)) range.setAttribute(name, node.getAttribute(name));
      }
      range.value = initial;
      range.addEventListener("input", () => {
        node.value = range.value;
      });
      node.addEventListener("input", () => {
        range.value = node.value;
      });
      const wrapper = element("span", { class: "slider" });
      wrapper.append(range, " ", node);
      return { node: wrapper, read: () => node.value };
    }
    return { node, read: () => node.value };
  }
}

customElements.define("io-schema-form", IoSchemaForm);
