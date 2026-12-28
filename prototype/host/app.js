// SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
// SPDX-License-Identifier: Apache-2.0

// The page of the host (form_host.py): lists the workflows of the TRS, if
// any, fetches the schema of the picked one (the query `tool`, `version` and
// `type` of the page), renders the form, sends the values to the host and
// shows the WES run request or the errors; with a WES configured, it can also
// submit the run. A proof of concept (see docs/adoption/form.md). The page
// has two tabs (tabs.js), Inputs (all of the above) and Outputs, with the
// mock outputs of the picked workflow (outputs-view.js).

import "./io-schema-form.js";
import { showOutputs } from "./outputs-view.js";
import { setUpTabs } from "./tabs.js";

// Before anything is fetched, so that a link to a tab opens it at once
setUpTabs(document.querySelector('[role="tablist"]'));

const form = document.querySelector("io-schema-form");
const result = document.querySelector("#request");
const attachments = document.querySelector("#attachments");
const submit = document.querySelector("#submit-run");
const run = document.querySelector("#run");
const status = document.querySelector("#wes");
const picker = document.querySelector("#workflow");
const outputs = document.querySelector("#outputs");
// The picked workflow, passed on to the host with every request
const pick = location.search;
let values = null;
// The number of submissions of the form: answers to an earlier one are late
let submissions = 0;

let schema, config;
try {
  [schema, config] = await Promise.all(
    [`api/schema${pick}`, "api/config"].map(async (path) => (await fetch(path)).json()),
  );
} catch (error) {
  status.textContent = `The host failed: ${error}`;
  outputs.textContent = "There are no outputs to show: the host failed.";
  throw error;
}
// `wes_token` says only whether the host sends a token: the page never sees it
status.textContent = config.wes
  ? `A WES is configured: a valid run request can be sent there${
      config.wes_token ? ", with an access token" : ""
    }.`
  : "No WES is configured: the run request is shown, not sent.";

// The workflows of the TRS; picking one loads the page for it.
if (config.workflows) {
  picker.parentElement.hidden = false;
  const none = new Option(config.trs_error ?? "(pick a workflow)", "");
  picker.append(none);
  for (const workflow of config.workflows) {
    const query = new URLSearchParams({
      tool: workflow.tool_id,
      version: workflow.version_id,
      type: workflow.descriptor_type,
    });
    const label = `${workflow.name} ${workflow.version_id} (${workflow.descriptor_type})`;
    const option = new Option(label, `?${query}`);
    option.selected = option.value === pick;
    picker.append(option);
  }
  picker.addEventListener("change", () => {
    location.search = picker.value;
  });
}

if (schema.errors) {
  // No schema: none picked, or the picked one can't be loaded
  document.querySelector("#description").textContent = schema.errors
    .map((error) => error.message)
    .join("\n");
  form.hidden = true;
  outputs.textContent = "There are no outputs to show: no workflow is picked, or it can't be loaded.";
} else {
  document.querySelector("#title").textContent = schema.title ?? "IO schema";
  document.querySelector("#description").textContent = schema.description ?? "";
  form.schema = schema;
  // The form's controls are focusable: no extra stop on the panel
  document.querySelector("#panel-inputs").removeAttribute("tabindex");
  // Not awaited: the form works while the outputs load
  showOutputs(outputs, schema, pick).then(() => {
    // The same for the other panel, if it has anything to focus
    if (outputs.querySelector("a, iframe, [tabindex]")) {
      document.querySelector("#panel-outputs").removeAttribute("tabindex");
    }
  });
}

// Largest request body that the host reads, in bytes (`MAX_BODY` of
// form_host.py). Checked here, as the host closes the connection on larger
// ones, and its answer may get lost
const MAX_BODY = 1024 * 1024;

// Posts JSON to the host; a failure (network, or an answer that isn't JSON)
// becomes an error of the request as a whole.
async function post(path, body) {
  const data = new Blob([JSON.stringify(body)]);
  if (data.size > MAX_BODY) {
    return { errors: [{ pointer: "", message: "The values are too large to send (over 1 MiB)." }] };
  }
  try {
    const answer = await fetch(`${path}${pick}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: data,
    });
    const reply = await answer.json();
    // Refused as a whole, e.g., from a foreign origin
    return reply.msg ? { errors: [{ pointer: "", message: reply.msg }] } : reply;
  } catch (error) {
    return { errors: [{ pointer: "", message: `The host failed: ${error}` }] };
  }
}

// Shows the files that are attached to the run request (`workflow_attachment`).
// Their content is what the user entered: set as text, never as HTML
function showAttachments(files) {
  attachments.replaceChildren(
    ...files.flatMap((file) => {
      const name = document.createElement("h3");
      name.textContent = `Attachment: ${file.name}`;
      const content = document.createElement("pre");
      content.textContent = file.content;
      return [name, content];
    }),
  );
}

form.addEventListener("io-schema-form-submit", async (event) => {
  submissions += 1;
  const submission = submissions;
  // The shown request is outdated: no run of it from here on
  submit.hidden = true;
  run.textContent = "";
  const body = await post("api/params", event.detail.values);
  if (submission !== submissions) return;
  form.showErrors(body.errors ?? []);
  values = body.run_request ? event.detail.values : null;
  result.textContent = body.run_request
    ? JSON.stringify(body.run_request, null, 2)
    : "(none: the values have errors)";
  showAttachments(body.attachments ?? []);
  submit.hidden = !(config.wes && values);
});

submit.addEventListener("click", async () => {
  submit.disabled = true;
  const submission = submissions;
  try {
    const body = await post("api/runs", values);
    // Shown in any case: the run may exist, also if the form was submitted
    // again in the meantime
    const earlier = submission === submissions ? "" : "For an earlier request: ";
    run.textContent = `${earlier}${
      body.run_id
        ? `Run ${body.run_id}: ${body.state ?? "state unknown"}`
        : (body.errors ?? []).map((error) => error.message).join("\n")
    }`;
  } finally {
    submit.disabled = false;
  }
});
