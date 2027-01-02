# Form proof of concept

`prototype/host/` holds a minimal form and a host for it: an IO schema is
enough to render a run form, to validate the values with the schema's own
error messages, and to turn them into a WES run request. It depends on
nothing but this repository: no Cloud Components, no portal, no JavaScript
framework, and no build step.

**A proof of concept, not a product:** the form and the host show that the
profile works on its own. They aren't a reference client, aren't maintained
like the `ga4gh-io-schema` package, and aren't for deployment: the host has
no authentication, serves one schema, and submits a run only if it is
given the URL of a WES and the user asks for it. Portals adopt the
profile with their own components (see [Portals and clients](portals.md)).

## Run it

To run it with the TRS stub, as the whole prototype with Docker Compose, see
[Prototype](prototype.md#run-it).

In a checkout of this repository, with the package installed (`pip install
-e .`), one command starts the host for the schema of the [end-to-end
demo](demo.md):

```bash
python prototype/host/form_host.py
```

Then open <http://127.0.0.1:8000/>. The page shows a form for the inputs of
the demo workflow: a field for the aligned reads, a slider with a number
field for the minimum mapping quality, and a choice of read filters.

- Enter a mapping quality of 61 and submit: the field shows "The minimum
  mapping quality is a whole number from 0 to 60", the
  `x-ga4gh-error-message` of the schema, and the form says that `reads` is
  required.
- Enter the values of `examples/demo/values.json` (the URL of the reads, 20,
  `proper_pairs`) and submit: the page shows the WES run request, with the
  `workflow_params` of [Run it from the command
  line](demo.md#2-run-it-from-the-command-line) (the names qualified by the
  WDL entry point), `workflow_type` `WDL`, `workflow_type_version` `1.1`
  and the `workflow_url` (see `--trs-url`).

Options:

- `--schema PATH_OR_URL`: another default IO schema, as a file or an
  `http(s)` URL, e.g., the TRS URL of the file `ga4gh-io.schema.json` of a
  tool version
  (`.../tools/{id}/versions/{version_id}/{type}/descriptor/ga4gh-io.schema.json`,
  see [Discovery by clients](trs.md#discovery-by-clients)); a `FileWrapper`
  must have the schema in `content`. With `--trs-url` and without
  `--schema`, there is no default schema: users pick a workflow.
- `--allow-scheme SCHEME` (repeatable): the allow-list of URI schemes of
  file references, as for [`wes-params`](../tools/wes-params.md); the
  default is `drs` and `https`.
- `--trs-url URL`: the base URL of a TRS API (e.g.,
  `http://127.0.0.1:8080/ga4gh/trs/v2` for the [TRS
  stub](prototype.md#trs-stub)). The page lists its tool versions, per
  descriptor type, and users pick one: the host takes the IO schema from
  the files of the tool version (the file of type `IO_SCHEMA`, or else
  `ga4gh-io.schema.json` of type `OTHER` in the directory of the primary
  descriptor, matched as [Matching file
  entries](trs.md#matching-file-entries) says), validates it against the
  profile, and rejects it if its `x-ga4gh-workflow` names another tool,
  version or descriptor type, or a checksum that the primary descriptor
  doesn't have (step 2 of the guide, with the [workflow block
  check](../tools/verify.md)). A schema whose checksum can't be
  compared is used, unverified, without a note on the page.
  The `workflow_url` of the run request is the TRS URL of the plain
  primary descriptor, by the path that TRS lists for it
  (`.../PLAIN_{type}/descriptor/{path}`, see [Workflow URLs in
  TRS](../specification/engine-bindings.md#workflow-urls-in-trs)). For the
  default schema, the `workflow_url` is the same URL for the tool version
  that `x-ga4gh-workflow` names (`trs_tool_id`, `trs_version_id`), by its
  `primary_descriptor_path` if it has one. Without `--trs-url`, or if the
  schema names no tool version, the `workflow_url` is
  `primary_descriptor_path`, which a WES resolves against files attached
  to the request; the host doesn't attach the workflow. Without either, valid values get
  an error that no workflow URL is known.
- `--wes-url URL`: the base URL of a WES API (e.g.,
  `https://wes.example.org/ga4gh/wes/v1`). With it, the page shows a
  button "Send to WES" under a valid run request: the host posts the
  request to `POST /runs` of the WES, as `multipart/form-data`, with a
  sample sheet that the user filled in as `workflow_attachment`, and shows
  the run id and the state from
  `GET /runs/{run_id}/status`. Without it, nothing is ever sent. The WES
  must be able to fetch the `workflow_url` and the input files, so with a
  default schema, `--wes-url` needs `--trs-url` and a schema that names its
  TRS tool version; the host refuses to start otherwise. Workflows picked
  in the TRS always have a TRS `workflow_url`, except with `--wes-profile`
  (see below). An empty `--wes-url` is the same as none.
- `--wes-profile conquest`: builds run requests for
  [Conquest](https://github.com/anuragxxd/conquest), which doesn't fetch
  workflows from TRS URLs; see [Run requests for
  Conquest](#run-requests-for-conquest). The default is the environment
  variable `WES_PROFILE`; if both are empty, run requests are plain WES
  requests with the TRS URL.
- `--mock-outputs-dir DIR`: a directory whose subdirectories are workflows
  (for example, `examples/workflows`); the host serves the [mock
  outputs](#mock-outputs) that they have. Without it, no workflow has any.
- `--host` and `--port`: the address to bind; the default is
  `127.0.0.1:8000`.

A WES that checks access tokens (e.g., OIDC access tokens) needs a bearer
token with each request. The host reads it from the environment, never from
the command line, whose arguments show up in process lists:

- `WES_TOKEN`: the token itself, the variable that `conquest.py` of the
  [end-to-end demo](demo.md) reads too;
- `WES_TOKEN_FILE`: the path of a file that holds it, e.g., a mounted
  secret; whitespace around the token (a final line break) is dropped.

Setting both is an error, and so is a token that isn't a bearer token as
[RFC 6750](https://www.rfc-editor.org/rfc/rfc6750#section-2.1) defines it
(letters, digits and `-._~+/`, then any number of `=`). Empty variables
count as unset. The host sends the token as `Authorization: Bearer <token>`
on both requests to the WES (`POST /runs` and the status request), and
only there: never to the TRS, and not to the target of a redirect. It
sends it over `https` only, and refuses to start with a token and an
`http` WES URL, unless the WES is on a loopback name (`localhost`,
`127.0.0.1`, `::1`, for local tests). Without `--wes-url`, a token is
ignored, with a note. The token never reaches the page: `/api/config` says
only whether one is set (`"wes_token": true`), the host never prints it,
and where the WES quotes it in an answer (a run id, a state, the reason of
an error), the host replaces it with `[redacted]`.

A token in the environment is a demo convenience: it expires, and has to be
renewed by hand, with a restart of the host. A portal sends the token of
the logged-in user instead.

### Run requests for Conquest

Conquest runs a workflow from a GitHub repository at a commit. With
`--wes-profile conquest`, the host rewrites the run request as
`conquest.py` of the [end-to-end demo](demo.md) does, with the same code:

- `workflow_url` is the GitHub repository;
- `workflow_engine_parameters` has the commit (`revision`) and the path of
  the primary descriptor in the repository, by the name that Conquest has for
  the workflow type: `main_workflow_path` for `WDL`, `main_script` for `NFL`
  and `snakefile` for `SMK`.

The page shows this request, and "Send to WES" sends the same one. For
example, for the demo workflow:

```json
{
  "workflow_params": {"...": "..."},
  "workflow_type": "WDL",
  "workflow_type_version": "1.1",
  "workflow_url": "https://github.com/elixir-cloud-aai/ga4gh-io-schema",
  "workflow_engine_parameters": {
    "revision": "<SHA>",
    "main_workflow_path": "examples/demo/demo.wdl"
  }
}
```

The host takes the three values from the `url` that the TRS has for the
primary descriptor, which must have one of these forms, with a full commit
SHA (40 lowercase hex digits):

```text
https://raw.githubusercontent.com/<owner>/<repo>/<sha>/<path>
https://github.com/<owner>/<repo>/blob/<sha>/<path>
```

`register.py` of the demo registers such a URL. With any other URL, or none,
valid values get an error instead of a run request, and nothing is sent. The
host refuses, among others, branches and tags, short SHAs, other hosts,
queries, paths with `..` or with characters other than letters, digits,
`.`, `_`, `-` and `/`, and paths that don't end with the one that the TRS
lists for the primary descriptor. The same goes for workflows of other types, such as
`CWL`.

- **Not for the TRS stub:** the stub gives its own address as the `url` of
  its descriptors, so all its workflows, those of `make demo`, are refused.
  Use a TRS where the workflows are registered with GitHub URLs. The profile
  needs `--trs-url` and no `--schema`, as the source comes from the entry
  picked in the TRS; the host refuses to start otherwise.
- **The TRS is trusted for the source:** the host doesn't fetch the file from
  GitHub, so it doesn't notice if the file there differs from the descriptor
  in the TRS, for which it checks the checksum of the schema.
- **Nextflow scripts:** Nextflow before 26.04 also needs the repository's
  default main script (`main.nf`, unless its configuration names another),
  even when `main_script` names a different file
  ([nextflow-io/nextflow#4465](https://github.com/nextflow-io/nextflow/issues/4465)).
  Conquest runs such versions, so a workflow in a repository without that
  script fails. The [fork of ELIXIR
  On-Cloud](https://github.com/elixir-cloud-aai/conquest) works around it.
- **Versions:** the profile sends the `descriptor_type_version` of the schema
  as `workflow_type_version`, unchanged. Conquest refuses versions that it
  doesn't support: for Snakemake, it takes exact versions of the engine (for
  example, `9.17.3`), not `8` as in the seeded "Little report".
- **File references:** `conquest.py` allows `https` and `s3` inputs for
  Conquest; the host allows `drs` and `https` by default. Set
  `--allow-scheme https --allow-scheme s3` for the same. The profile doesn't
  change the allow-list, and the Compose stack has no setting for it.
- **Sample sheets** that you fill in would be attached to the request, and
  Conquest ignores attached files (see [Known limits](#known-limits)). The
  host refuses them; enter the URL of a sheet instead.
- **A workaround:** the profile can be removed once Conquest runs workflows
  from TRS URLs
  ([anuragxxd/conquest#22](https://github.com/anuragxxd/conquest/issues/22),
  [anuragxxd/conquest#23](https://github.com/anuragxxd/conquest/issues/23)).
  It has been tested with a mock server only, not with a Conquest instance.

### WES and TRS URLs

`--trs-url` and `--wes-url` must be `http(s)` URLs without credentials:
the host's error messages, which name these URLs, reach the browser. It
refuses URLs with user information (`user:password@`), and URLs with a
query or a fragment (`?…`, `#…`), which a base URL has no use for and which
could hold a token; the error doesn't repeat the URL. The path isn't checked:
don't use a URL with a secret in its path, which the host would show.

The host validates the schema against the profile when it starts, and
exits with status 1 if the schema can't be read or doesn't comply. It
prints the `workflow_url` that it uses and whether a WES is configured. It
reads at most 16 MiB of each answer of the TRS and the WES, and of a schema
from a URL. A larger answer is treated like one that can't be read: an
error (502) for the list of workflows, the schema and the run request, and,
as for any failure of these optional requests, an unknown state of the run
or an unverified checksum for the state and the primary descriptor.

## How it works

| File | What it is |
| --- | --- |
| `form_host.py` | The host: Python standard library and this package (with `--wes-profile`, also the scripts in `examples/demo/`). Serves the page and the schema, validates the values, builds the run request and, if configured, submits it. |
| `sheets.py` | Writes the rows of a sample sheet to a CSV or TSV file, by the rules of [Writing tabular files](../specification/keywords.md#writing-tabular-files). |
| `mock_outputs.py` | Finds and reads the [mock outputs](#mock-outputs) of the seeded workflows. |
| `form.js` | The logic of the form, without the DOM: the control of each input, hidden inputs, and how the text of a control becomes a value. |
| `io-schema-form.js` | `<io-schema-form>`, a plain web component that renders the fields of `form.js` and emits the values. |
| `index.html`, `app.js`, `form.css` | The page: fetches the schema, renders the form, sends the values to the host and shows the run request with its attachments, the run, or the errors. `form.css` is plain CSS with no external fonts or files, so the page works offline; each colour has a light and a dark value. |
| `outputs.js` | The logic of the Outputs tab, without the DOM: the viewer of each output, the URLs that may be used, the limits, and how a table is read. |
| `outputs-view.js` | Renders the [mock outputs](#mock-outputs) by their viewers, or as downloads. |
| `tabs.js` | The tabs of the page, Inputs (the form and the run request) and Outputs (the mock outputs), with the keys of the ARIA tab pattern; the open tab is kept in the URL fragment (`#outputs`). |
| `theme.js` | The colour scheme of the page: the system's, or light or dark as picked with the buttons in the header and kept in the browser's `localStorage`. Runs before the page is painted, so that it doesn't flash in the other scheme. |

The steps of the [guide for portals and clients](portals.md#guide-for-portals-and-clients)
are split between the two:

- **The form** renders the inputs (step 4) with the widgets of [Input
  widgets](../specification/widgets.md#input-widgets), and falls back to
  the type, `format` and `enum` of an input for widgets that it doesn't know
  or that don't fit. Hidden inputs go under "Advanced", except those that
  users must set; "Advanced" opens when an input in it has an error. An
  optional object whose members all have their defaults is left out. Text
  from the schema is set as text, never as HTML (step 5). Inputs that the
  user leaves empty are left out of the values; defaults are prefilled.
- **The host** validates the schema offline (step 3), validates the values
  against `inputs` with the [Python validator](../tools/validator.md)
  (step 7), checks the file reference values (step 6) and builds the
  run request with [`wes-params --request`](../tools/wes-params.md)
  (step 8).
  Every failure gets the `x-ga4gh-error-message` that covers it, by the
  rules of [Error messages](../specification/keywords.md#error-messages),
  or the validator's message; the form shows each error next to its input,
  and errors of the values as a whole (e.g., a missing required input)
  above the button.

### Sample sheets

For a file reference with `x-ga4gh-tabular-schema`, the form offers a table
next to the URL field ("Enter a URL" or "Fill in a table"), with one column
per property of the rows, in the order of the schema, and the controls that
the form has for the type of the column. Titles are the headers, with the
descriptions under them.

- **Which sheets:** those that [Writing tabular
  files](../specification/keywords.md#writing-tabular-files) covers and the
  host can attach: `mediaType` `text/csv` or `text/tab-separated-values`,
  no `compression`, no `schemes` (which rule out a relative path), and rows
  that are objects with `properties` written in place. The form also needs
  columns that hold one value, not lists, objects or values of any type, and
  an input that takes the names of the files (no `pattern` or length limit
  that rejects one, and no `enum`, `const`, `allOf`, `anyOf`, `oneOf`, `not`
  or `if`, which the form doesn't evaluate).
  All other file references get the URL field only.
- **Checks:** the host checks the rows against the hint before it builds
  the request, and each error shows in its cell: the
  `x-ga4gh-error-message` of the column, or the validator's message. An
  empty cell counts as missing (also of a `boolean` column, whose cells have
  an empty choice), because the file can't tell the two apart:
  it is an error in a required column ("A value is required."), and isn't
  checked in an optional one. A column's message doesn't cover a missing
  cell, but one of the row schema does (see [Error
  messages](../specification/keywords.md#error-messages)); it is shown for
  the row. File references in cells must be absolute URIs with a scheme of
  the column's `schemes` and of the allow-list (`--allow-scheme`); in a
  schema with conditions, only the file references that apply to the cell
  count, as for the other inputs. The host refuses text in cells if the
  schema of the rows has `$dynamicRef`, or a schema in `contains`,
  `unevaluatedItems` or `unevaluatedProperties`, which it doesn't follow
  and which could hide a file reference. A row with a member that isn't a column
  (only possible over the API) is an error, so that no value gets lost. Whole
  numbers beyond 2^53 are an error in an `integer` column, because the
  browser would round them. The checks are a convenience of the client: the
  profile doesn't require a server to validate the rows, but the execution
  side still has to check the file references in them (see [File references
  in tabular files](../specification/files.md#file-references-in-tabular-files)).
- **The file:** the host writes the rows to `samplesheet.csv` (or `.tsv`;
  further sheets are `samplesheet-2.csv` and so on) and sets the input to
  this relative path. Cells are written as they are and quoted where the
  dialect says so; what a file can't hold (control characters; in TSV, tabs
  and line breaks) is an error of the cell. Cells that start with `=`, `+`,
  `-` or `@` are not changed either, so a spreadsheet program may run them
  as formulas: take care if you copy the content into one.

The host's API, for the page:

- `GET /api/schema`: the IO schema.
- `GET /api/config`: `{"wes": true}` if a WES is configured, else
  `{"wes": false}`, and `wes_token`: whether the host sends a token to the
  WES (a boolean, never the token); with a TRS, also its `workflows`
  (`tool_id`, `version_id`, `descriptor_type`, `name`), or an empty list
  and `trs_error` if they can't be listed.
- With a TRS, the query `?tool=...&version=...&type=...` picks a workflow
  for `/api/schema`, `/api/params` and `/api/runs`; a workflow that can't
  be loaded gets `502`, and a request without a pick and without a
  default schema gets `404`.
- `POST /api/params` with the values as JSON: `200` with
  `{"run_request": {"workflow_params": {...}, "workflow_type": "WDL",
  "workflow_type_version": "1.1", "workflow_url": "..."}}`, or `400` with
  `{"errors": [{"pointer": "/min_mapq", "message": "..."}]}`, where
  `pointer` is the location of the value in the values (JSON Pointer). The
  value of a sample sheet can also be the array of its rows (for example,
  `{"input": [{"sample": "S1", ...}]}`): then `run_request` has the
  relative path of the file, `attachments` the file (`[{"name":
  "samplesheet.csv", "media_type": "...", "content": "..."}]`), and
  `pointer` names the row and the column (`/input/0/sample`).
- `POST /api/runs` with the values as JSON: as `/api/params`, and submits
  the request, with the attachments, to the WES: `200` with `{"run_request": {...}, "run_id":
  "...", "state": "QUEUED"}` (`state` is `null` if it can't be read),
  `404` if no WES is configured, or `502` if the WES fails, each with an
  error of the request as a whole (`pointer` `""`). WES can't tell a
  repeated request from a new one: if the WES got the request and the answer
  is missing (a timeout or lost connection), the message says that the run
  may have started.

`tests/test_form_host.py` tests the host (values to the run request, the
error messages, the HTTP API, and the submission to a local fake WES),
`tests/test_mock_outputs.py` the mock outputs,
`tests/test_sheets.py` sample sheets (the rows to the file and the
attachment), `tests/js/form.test.mjs` the logic of the form (controls,
hidden inputs, tables, values from the controls),
`tests/js/outputs.test.mjs` the viewers of the outputs, and
`tests/js/tabs.test.mjs` and `tests/js/theme.test.mjs` the tabs and the
colour scheme of the page; see
[Development](../development.md#javascript-tests-nodejs).

### Mock outputs

The host runs no workflow and reads no outputs of a WES. With
`--mock-outputs-dir`, it serves outputs that stand in for those of a run (see
[Mock outputs](testbed.md#mock-outputs) of the testbed). A workflow has them
if its directory holds, next to the IO schema, the normalised outputs object
of a made-up run (`mock-outputs.json`), whose URIs start with
`https://mock-run.example.org/outputs/`, and the files (`mock-outputs/`):

- `GET /api/outputs`, with the query that picks a workflow, as for
  `/api/schema`: `{"schema": {...}, "mock_outputs": {...}}`, the IO schema
  and the normalised outputs object, with the URLs of the files on the host.
  The page reads the outputs by this schema, so that both are of the same
  state after an edit. `mock_outputs` is `null` if the workflow has none.
- `GET /api/outputs/file?tool=...&version=...&type=...&path=...`: a file, by
  the URL in the object. With `&download=1`, it comes as an attachment
  (`Content-Disposition`), for outputs that a page offers for download. With
  `&max_bytes=N`, a file of more than `N` bytes gets `413`. With
  `&max_pixels=N`, so does an image of more than `N` pixels, by the size in
  its header, and any file that isn't PNG or JPEG by its content; `HEAD`
  doesn't read the file and ignores this limit.

The host answers `HEAD` as `GET`, without the body, for these and all its
other paths. The directory is found by the ids in `x-ga4gh-workflow`, and
everything is read again on each request. The files are treated as untrusted,
as [Rendering schemas and
outputs](../security.md#rendering-schemas-and-outputs) says:

- **Only listed files:** a file that the object doesn't list gets `404`, and
  so does one behind a symbolic link. An object that lists an unsafe path
  (for example, with a `..` segment, by the checks for [listed
  paths](../specification/outputs.md#x-ga4gh-output-glob)) is an error
  (`500`), and none of its files is served.
- **No scripts in the origin of the page:** every file has
  `X-Content-Type-Options: nosniff` and the policy `sandbox; default-src
  'none'; img-src data:; style-src 'unsafe-inline'`, so that a report that
  is opened on its own or in a frame runs no scripts and loads nothing. The
  headers don't protect a page that reads a file and puts it into its own
  document: it still has to escape text and sandbox HTML.

The Outputs tab shows the outputs of the object in the order of the schema,
each with its title and description as text. A list of files, or files keyed
by sample, has one entry per file, with the viewer of `items` or
`additionalProperties`:

| `x-ga4gh-ui-widget` | What the page shows | Accepted | At most |
| --- | --- | --- | --- |
| `table-viewer` | A table with the first record as its header, each cell set as text | `text/csv` (with quotes), `text/tab-separated-values` (without) | 1 MiB; the first 100 rows and 50 columns |
| `html-viewer` | A frame with an empty `sandbox` attribute, which loads the file from the host with the policy above | `text/html` with that policy | 5 MiB |
| `custom:image-viewer` | An image | `image/png`, `image/jpeg`; not SVG, which can hold scripts | 5 MiB; 25 million pixels |
| None, or another | A download link | Any file | |

- **Checks first:** the page checks the content type and the size that the
  host sends before a viewer gets the file. A file that doesn't pass, or
  is too large, gets a note and the download link; so does one whose check
  takes longer than 60 seconds. Frames and images load the file by a URL with
  `max_bytes`, so the limit also holds if the file has grown since. The host
  sets the content type by the extension of the file (`.csv`, `.tsv`,
  `.html`, `.png`, `.jpg`, `.jpeg` or `.txt`); all others are only bytes, for
  download.
- **Small files, huge images:** a small file can hold an image that takes
  gigabytes of memory to show. The URL of an image therefore has
  `max_pixels`, too: the host reads the size of the image from the bytes that
  it sends, and refuses those over the limit. It also refuses JPEG files with
  more than 100 scans, which take minutes to decode. This doesn't cover
  images inside a report.
- **Only files on the host:** the page fetches and links a URL only if its
  scheme is `http` or `https` and it is one of the host's own file URLs, for
  the picked workflow. Any other value (for example, `javascript:`, or the URL
  of another server or workflow) is shown as text. The page uses the URLs with
  its own scheme, so they also work behind a proxy that adds TLS, if it passes
  on the `Host` header.
- **Downloads** go through the host as attachments, never as a direct link.
  Control characters and characters that change the direction of text are
  replaced in the names of files and samples that the page shows, and in the
  names of downloads.
- **A frame with a URL, not `srcdoc`:** a document in `srcdoc` inherits the
  policy of the page (`default-src 'self'`), which blocks the inline styles
  and `data:` images of a report. With the file URL, the report has its own,
  stricter policy, and that of the page stays as it is.

## Known limits

What the proof of concept leaves out, on purpose:

- **Sample sheets are part of the request:** the cells that a user enters
  are sent to the WES with the run request and end up where the WES keeps
  its requests, unlike a sheet given by its URL. Don't enter sensitive data
  (for example, patient identifiers) in a demo.
- **Sample sheets need a WES that takes attachments** and passes them to
  the engine. The WES API doesn't tell whether a server does, and some drop
  them without an error, so that the run doesn't find the sheet, for
  example, Conquest
  ([anuragxxd/conquest#21](https://github.com/anuragxxd/conquest/issues/21)).
  With such a server, store the sheet elsewhere and enter its URL. The host
  takes at most 1 MiB of values per request, sheets included; the table has
  no import, export or paste of several cells.
- **Minimal submission:** it sends the four fields of the run request
  and sample sheets that the user filled in, and nothing else: no `tags`, no
  `workflow_engine_parameters` (except with `--wes-profile`) and no other
  attachments, so it works only
  with a WES that can fetch the `workflow_url`, or with
  [Conquest](#run-requests-for-conquest). Its only credential is one bearer token from the
  environment (see [Run it](#run-it)), the same for every user of the
  page; without one, the WES must accept anonymous runs. It reads the
  state once and doesn't follow the run. `conquest.py` of the [end-to-end
  demo](demo.md) submits runs to Conquest from the command line, and waits
  for their outputs.
- **Outputs are mock data only:** the Outputs tab never shows the outputs of
  a run, also not of one sent from the page. For those, a client would get
  the normalised outputs object from an [output
  normaliser](../tools/outputs.md), and the files from the storage of the
  run, through a proxy that does what the host does here.
- **Simple viewers:** at most 50 outputs, 20 values per output and the
  limits of the table in [Mock outputs](#mock-outputs), and no way to page
  through the rest, which the tab says it leaves out; a table can't be sorted
  or searched; a frame has a fixed height; there is no viewer for text files;
  directories and values that aren't files show as text, cut at 1000
  characters; and hints behind `allOf`, `anyOf` or `oneOf` aren't followed
  (such files are downloads). Links in a report don't work: the frame can't
  open other sites, and shows an error page of the browser until you reload.
- **No check of the mock outputs:** neither the host nor the page validates
  the object against `outputs`, so an edited one that doesn't conform shows
  without the warning that [the normalised outputs
  object](../specification/outputs.md#the-normalised-outputs-object) asks for.
- **No checks of the workflow block of the default schema** (step 2 of
  the guide): only schemas picked in a TRS are checked. The
  engine binding comes from `x-ga4gh-workflow` only: a schema without a
  descriptor type (or, for WDL, an entry point) renders, but its values get
  the error that the binding is unknown, after they have passed validation.
- **Validation on the host:** the form doesn't validate in the browser; a
  client without a Python backend would validate with a [JavaScript
  validator](../tools/javascript.md) instead.
- **Plain controls:** file references are text fields for a URL or path
  (no DRS or S3 pickers), or a table for a sample sheet; `time` and `date-time` are text fields; a colour,
  once rendered, always has a value; arrays of strings or numbers are text
  areas with one value per line; arrays of objects, objects without
  `properties`, and unions other than those with a file reference are text
  areas for JSON. The form follows local `$ref`s (`#/...`) only. A slider
  takes `minimum` and `maximum` (not the exclusive bounds) and the step of
  `multipleOf`, counted from `minimum` as browsers do, so its positions
  fail validation if `minimum` isn't a multiple of `multipleOf`.
- **Tests:** the unit tests cover the host and the logic of the form
  (`form.js`). The rendering in a browser (`io-schema-form.js`, `app.js`) is
  covered by the [end-to-end test](prototype.md#test-it) only for the demo
  workflow, sample sheets and the mock outputs; the rest was checked by hand.
- **Descriptions** with `"x-ga4gh-description-format": "markdown"` are shown
  as plain text, which the guide allows.
- **Error messages:** the host looks for the message in every branch of the
  applicators at the location of a failure, not only in those on its
  evaluation path, and doesn't look through `contains`,
  `unevaluatedProperties` or `unevaluatedItems`. Of the messages at a
  location, it takes the first in a breadth-first search from the
  schemas of the location, which can differ from the outermost on the
  evaluation path (e.g., a message in an `allOf` of the enclosing object
  wins over one behind the property's `$ref`); it doesn't follow
  `$dynamicRef`.
- **Defaults of file references** are prefilled without the checks of
  step 6; the host checks them when the values are sent.
- **Not hardened:** no authentication of its users, no TLS; the host binds
  to `127.0.0.1` by default. With a WES token, anyone who can reach the
  host submits runs under the token's identity. It sends a Content
  Security Policy that allows only its own files. It takes values only as
  JSON (`Content-Type: application/json`) and only from its own pages,
  opened under a loopback
  name (`localhost`, `127.0.0.1`, `::1`) or the address that it binds
  (`Host` and `Origin` headers), so that other web pages can't make it
  submit runs; other requests get `415` or `403`. It answers the reads of
  its API (`GET /api/...`) under those names only, too. This guards against
  browsers only and is no access control: anyone who can reach the host
  can use it, so keep it on a loopback address.
