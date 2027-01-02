# Prototype

The prototype shows on a single laptop, without outside services, that an IO
schema is enough to get from a workflow in a tool registry to a WES run
request: a portal finds the workflow in TRS, renders a form from its IO
schema and builds the request. Its parts live in `prototype/` of this
repository, apart from the specification, the package and its tools.

**A proof of concept, not a product:** the parts implement only what the
demonstration needs, aren't maintained like the `ga4gh-io-schema` package,
and aren't for deployment: no authentication, no TLS, no persistence (see
[What it doesn't do](#what-it-doesnt-do)).

## Prerequisites

- Git, and Docker with Docker Compose v2 (`docker compose`); `make`, for
  the short commands.
- Ports `8000` and `8080` free on `127.0.0.1` (or others, see
  [Testbed](testbed.md#run-it)).
- A current web browser: the colours of the page use the CSS function
  [`light-dark()`](https://developer.mozilla.org/en-US/docs/Web/CSS/color_value/light-dark)
  (Chrome 123, Firefox 120, Safari 17.5 or later).
- Network access for the first build only: it pulls `python:3.13-alpine`
  and installs this package with the versions of its dependencies locked
  in `uv.lock`, from PyPI. Nothing else
  leaves the laptop; no account, token or outside service is needed.

## Run it

One command, in a fresh clone of this repository:

```bash
git clone https://github.com/elixir-cloud-aai/ga4gh-io-schema.git
cd ga4gh-io-schema
make demo
```

`make demo` runs `docker compose -f prototype/compose.yaml up --detach
--build --wait`, with `TRS_URL`, `WES_URL`, `WES_PROFILE` and the variables
of a WES token set empty (so that the stack uses the stub and sends nothing,
whatever the shell or a `.env` file says).
Compose builds one small image, starts two services and waits until both
are healthy:

| Service | Port | What it is |
| --- | --- | --- |
| `trs-stub` | `127.0.0.1:8080` | The [TRS stub](#trs-stub), with the demo workflow (`examples/demo/`), the [seeded workflows](testbed.md#the-seeded-workflows) (`examples/workflows/`) and their IO schemas, read from the checkout on every request. |
| `host` | `127.0.0.1:8000` | The [host of the form](form.md), which picks workflows from the stub (`--trs-url http://trs-stub:8080/ga4gh/trs/v2`) and serves the [mock outputs](testbed.md#mock-outputs) of the checkout (`--mock-outputs-dir examples/workflows`). |

Then open <http://127.0.0.1:8000/>. `make demo-down` stops the stack and
removes its containers. The [testbed](testbed.md) page has the details:
other ports, the seeded workflows, and how to [play
around](testbed.md#play-around) with the schemas while the stack runs.

## Walkthrough

The page plays the portal: it knows a TRS and, optionally, a WES, and
nothing about any workflow. Each step uses only what the IO schema and
the GA4GH APIs give it. The workflow list is in the header; on wide
screens, the run request is shown next to the form and stays in view
while the form scrolls (under the form on narrow screens).

Under the header and the banner, two tabs: **Inputs**, open by default,
has steps 2 to 5 below; **Outputs** has [step
6](#6-look-at-the-outputs-mock-data), with mock outputs, not those of a
run. The arrow keys, Home and End move between the tabs; the open tab is
kept in the URL (`#outputs`), so that a reload or a link opens it again,
and picking another workflow keeps it open.

The buttons **System**, **Light** and **Dark** in the header set the colour
scheme of the page. It follows the system until you pick light or dark; the
browser remembers your pick for this address, also after a reload, and
"System" goes back to following the system. If the browser blocks storage,
the buttons still work, but a pick is lost when the page loads again (also
when you pick another workflow).

### 1. Pick a workflow in TRS

![The page lists the workflows of the TRS stub in its header; no form is
shown before a pick.](../assets/prototype/pick.png)

The list "Workflow in TRS" comes from `GET /tools` of the stub: one entry
per tool version and descriptor type. Pick "I/O Schema demo 1.1.0 (WDL)".
The host then lists the files of that tool version, finds the IO schema
(`ga4gh-io.schema.json` of type `OTHER`, next to the primary descriptor, as
the stub serves it; a file of type `IO_SCHEMA` would come first, see
[Discovery by clients](trs.md#discovery-by-clients)), fetches it, validates
it against the profile, and checks that its `x-ga4gh-workflow` names this
tool version and descriptor type, and the checksum of the primary
descriptor that the stub serves (with the [workflow block
check](../tools/verify.md)).

**What it shows:** a client finds the schema of any tool version through
the plain TRS API, by the [publishing convention](trs.md#publishing-convention)
alone; TRS needs no extension, and the schema says which workflow it
describes ([identity](../specification/identity.md#the-workflow-block)),
so a schema can't be applied to the wrong workflow by mistake.

### 2. Fill in the form

![The form of the demo, with a mapping quality of 61 and the schema's
error message under the field.](../assets/prototype/form-errors.png)

The form is rendered from the schema: titles, descriptions, the required
mark, a file reference, a slider with its bounds, a
choice as radio buttons, and defaults. Enter the reads of
`examples/demo/values.json` and a mapping quality of 61, and submit: the
schema's own message for the field appears ("The minimum mapping quality is
a whole number from 0 to 60"), and no run request is built.

**What it shows:** one generic form renders any workflow's inputs, with
[widgets](../specification/widgets.md) and messages
(`x-ga4gh-error-message`) chosen by the workflow's author, not by the
portal; values are checked against the schema, including the [rules for
file references](../specification/files.md), before anything is sent.

### 3. See the WES run request

![The form with valid values, and the WES run request next to
it.](../assets/prototype/run-request.png)

Set the mapping quality to 20, pick `proper_pairs` and submit. The page
shows the run request that a WES gets:

```json
{
  "workflow_params": {
    "io_schema_demo.reads": "https://raw.githubusercontent.com/nf-core/test-datasets/3e548a3b34994380db1602506e0721fadbad6de1/data/genomics/sarscov2/illumina/bam/test.paired_end.bam",
    "io_schema_demo.min_mapq": 20,
    "io_schema_demo.read_filter": "proper_pairs"
  },
  "workflow_type": "WDL",
  "workflow_type_version": "1.1",
  "workflow_url": "http://trs-stub:8080/ga4gh/trs/v2/tools/ga4gh-io-schema-demo/versions/1.1.0/PLAIN_WDL/descriptor/demo.wdl"
}
```

**What it shows:** the [engine binding](../specification/engine-bindings.md)
turns the values into `workflow_params` in the shape that the WDL engine
expects (names qualified with the workflow name), and the schema gives
`workflow_type`, `workflow_type_version` and, with TRS, the `workflow_url`.
The user never chooses a workflow type or writes engine parameters, and
the portal has no code for this workflow or for WDL.

### 4. Fill in a sample sheet

![The form of the sample-sheet workflow with two rows filled in, and next
to it the run request and the attached CSV
file.](../assets/prototype/samplesheet.png)

Pick "Sample sheet 1.0.0 (NFL)". Its input is a CSV file whose columns the
schema describes with `x-ga4gh-tabular-schema`, so the form offers two ways
to give it: "Enter a URL", as for any file, or "Fill in a table". Choose the
table and enter a row, for example, `S1`, `https://data.example.org/S1_1.fastq.gz`,
nothing for the second reads, and `auto`. "Add row" and "Remove" change the
number of rows. A wrong cell shows the schema's message for its column: try
`S 1` as the sample. Then submit: the run request has the relative path of
the sheet, and the panel shows the file under it, as the run would get it:

```json
{"input": "samplesheet.csv"}
```

```csv
sample,fastq_1,fastq_2,strandedness
S1,https://data.example.org/S1_1.fastq.gz,,auto
```

**What it shows:** one hint in the schema is enough for a grid with the
right columns, controls and messages, and for the file that the workflow
reads, written by the [rules of the
profile](../specification/keywords.md#writing-tabular-files): no spreadsheet
program, and no upload before the run. The hint stays a hint: these checks
are a convenience of the client, and don't replace those of the execution
side, which has to check the [file references in the
rows](../specification/files.md#file-references-in-tabular-files).

Don't enter sensitive data: the cells are part of the request, and a WES
keeps them where it keeps its requests (see [Known
limits](form.md#known-limits) of the form).

### 5. Send it to a WES (optional)

With `WES_URL` set (see below), a button "Send to WES" appears under a
valid run request, in its panel. The host posts the request to
`POST /runs` of the WES and shows the run id and its state. Without
`WES_URL`, nothing is ever sent; the banner under the header says so.

**What it shows:** the request is a plain WES `RunRequest`; any WES that
can fetch the `workflow_url` can run it. For Conquest, which can't, set
`WES_PROFILE` (see below). A sheet that you filled in goes
along as `workflow_attachment`, so that run also needs a WES that passes
attachments to the engine; some servers drop them, for example, Conquest
([anuragxxd/conquest#21](https://github.com/anuragxxd/conquest/issues/21)).

### 6. Look at the outputs (mock data)

![The Outputs tab of "Little report": a report in a frame, a table, a plot
and a download link for the log.](../assets/prototype/outputs.png)

Pick "Little report 1.1.0 (SMK)" and open the tab **Outputs**. Nothing has
run: the files are [mock outputs](testbed.md#mock-outputs), the same
whatever you entered in the form, and a banner says so. The page shows each
output with the title and the description of the schema, by its viewer hint
(`x-ga4gh-ui-widget`):

- `report` (`html-viewer`): the HTML report, in a sandboxed frame. Its last
  line says "No script ran in this report.": a script in the file would
  change it, but the frame runs none.
- `summary` (`table-viewer`): the CSV file as a table. Markup in the cells,
  for example, `<b>markup</b>`, shows as text.
- `plot` (`custom:image-viewer`): the PNG image. The hint is a custom one
  that this page knows; other clients offer a download.
- `log`: a download link only, because the schema gives no viewer.

Every file also has a download link. The other workflows have no mock
outputs, and the tab says so.

**What it shows:** the same schema that makes the form says how to present
the results, and one client can do it safely for any workflow, by the rules
of [Rendering schemas and
outputs](../security.md#rendering-schemas-and-outputs). What the page
accepts is in [Mock outputs](form.md#mock-outputs) of the form.

### Point it at a real TRS or WES

Environment variables change the stack, without changing a file:

- `TRS_URL`: the base URL of another TRS API to pick workflows from, e.g.,
  a TRS-Filer instance with the demo registered (see [End-to-end
  demo](demo.md)). Only tool versions whose files include an IO schema can
  be filled in.
- `WES_URL`: the base URL of an existing WES API. The page then offers
  "Send to WES" under a valid run request and shows the run id and state.
  The WES must be able to fetch the `workflow_url`, so use it with a
  `TRS_URL` that the WES can reach: the stub is reachable only inside the
  stack.
- `WES_PROFILE=conquest`: for a `WES_URL` that is a Conquest instance, which
  runs workflows from GitHub, not from TRS URLs. The run request then names
  the GitHub repository, the commit and the main workflow file, taken from
  the URL that the TRS has for the primary descriptor (see [Run requests for
  Conquest](form.md#run-requests-for-conquest)). It works only with a
  `TRS_URL` whose descriptors have GitHub URLs at a full commit SHA, as
  `register.py` of the [end-to-end demo](demo.md) registers them. The
  workflows of the stub have none, so the host refuses them with an error.
  This is a workaround until Conquest runs workflows from TRS URLs
  ([anuragxxd/conquest#22](https://github.com/anuragxxd/conquest/issues/22),
  [anuragxxd/conquest#23](https://github.com/anuragxxd/conquest/issues/23)),
  and can be removed then. Empty, the default, means a plain WES request.
- `WES_TOKEN` or `WES_TOKEN_FILE`: a bearer token for a WES that checks
  access tokens, or the path of a file inside the `host` container that
  holds one (mount it, e.g., as a Compose secret in an override file). The
  host sends it to the WES only, over `https` only, never to the TRS or
  the page (see [Run it](form.md#run-it) of the form). Without either,
  the host sends no credentials, and the WES must accept anonymous runs.
  A token in the environment expires and has to be renewed by hand
  (restart the stack); a portal sends the token of the logged-in user
  instead.

`make demo` clears all of them, so that the local demo never sends anything.
`make demo-remote` starts the stack with them, and refuses to start without
`TRS_URL` and `WES_URL`; [Run it against a real TRS and
WES](#run-it-against-a-real-trs-and-wes) goes through a run step by step.

`TRS_URL` and `WES_URL` are fetched from inside the `host` container, where `127.0.0.1`
and `localhost` are the container itself, not your machine. A TRS or WES
that runs on your machine (e.g., a local TRS-Filer) needs an address that
the container can reach, such as the machine's address on the network, or
`host.docker.internal` where Docker provides it (Docker Desktop; on Linux,
only with `extra_hosts: ["host.docker.internal:host-gateway"]` added to the
`host` service). The service must also listen on that address: one bound
to `127.0.0.1` only (e.g., a port published as `127.0.0.1:8080:8080`)
can't be reached from the container; bind or publish it on the address
that `TRS_URL` or `WES_URL` names. The stub binds port 8080 on your machine
(`127.0.0.1:8080`), which is also the default port of TRS-Filer: run one of
them on another port.

```bash
TRS_URL=https://trs.example.org/ga4gh/trs/v2 \
  WES_URL=https://wes.example.org/ga4gh/wes/v1 \
  docker compose -f prototype/compose.yaml up --detach --build --wait
```

For a Conquest instance that checks tokens, set the token in the environment
first (`WES_TOKEN`, see above), then:

```bash
TRS_URL=https://trs.example.org/ga4gh/trs/v2 \
  WES_URL=https://conquest.example.org/ga4gh/wes/v1 WES_PROFILE=conquest \
  docker compose -f prototype/compose.yaml up --detach --build --wait
```

With the stub, the `workflow_url` names the stub inside the stack
(`http://trs-stub:8080/...`), which no WES outside can fetch: that is why
the stack sends nothing by default.

Without Docker, run the two parts directly (Python 3.11.5 or later, with this
package installed: `pip install -e .`), each in its own terminal:

```bash
python prototype/trs-stub/trs_stub.py
python prototype/host/form_host.py --trs-url http://127.0.0.1:8080/ga4gh/trs/v2
```

This serves the WDL demo only; for the seeded workflows and the mock outputs
too, add `--workflow examples/demo --workflows-dir examples/workflows
--reload` to the first command and `--mock-outputs-dir examples/workflows` to
the second.

## Run it against a real TRS and WES

`make demo` stops at the run request. This path goes on from there: the demo
workflow is registered in a TRS of your own, the page picks it there and
submits it to a WES, and the outputs of the run are normalised by the IO
schema. Unlike `make demo`, it sends requests to the services that you name,
and the WES runs a workflow. It uses public test data; don't enter sensitive
data.

You need, besides the [prerequisites](#prerequisites) of the demo:

- **A TRS that the WES can reach,** where you may register tools, for
  example, a [TRS-Filer](https://github.com/elixir-cloud-aai/trs-filer)
  deployment. The TRS stub won't do: only the stack itself reaches it. Reading
  must need no token: the host sends none to the TRS, and a WES that fetches the
  workflow has none for it.
- **A WES that runs WDL 1.1** and can fetch the test data (from
  `raw.githubusercontent.com`) and the samtools image (from `quay.io`). It
  must fetch workflows from TRS URLs, or be a
  [Conquest](https://github.com/anuragxxd/conquest) instance, for which the
  host builds another request (see [Run requests for
  Conquest](form.md#run-requests-for-conquest)).
- **Access tokens,** if the two check them: one that may write tools for the
  TRS (used in steps 2 and 6 only), and one that may start runs for the WES. Both then need `https` URLs.
- **Python** (3.11.5 or later) with this package, for steps 2 and 5.
- **A checkout at a pushed commit:** the URL of the workflow in TRS names the
  commit, and Conquest fetches the workflow by it.

The commands are for Bash, and run in the root of the checkout, all in the same
terminal.

### Step 1: name the services

```bash
pip install -e .
export TRS_URL=https://trs.example.org/ga4gh/trs/v2
export WES_URL=https://wes.example.org/ga4gh/wes/v1
curl -sS "$TRS_URL/tools"
curl -sS "$WES_URL/service-info"
```

Expected: a JSON array of tools (`[]` if there are none), and a JSON object
whose `workflow_type_versions` has `1.1` for `WDL`.

If not:

- `404` or an HTML page: the URL isn't the base URL of the API; it ends with
  the version, as above.
- `401` or `403` from the TRS: it doesn't let you read without a token; use
  another one.
- No `1.1` for `WDL`: the WES may refuse the run in step 4; use another one.
- The services answer here, but the WES can't reach the TRS: you can't see it
  yet; the run fails in step 5.

If the services check tokens, set these, too. `read -rs` keeps them off the
screen and out of the shell history: paste the token and press Enter.

```bash
read -rs TRS_TOKEN && export TRS_TOKEN
```

```bash
read -rs WES_TOKEN && export WES_TOKEN
```

For Conquest only:

```bash
export WES_PROFILE=conquest
```

### Step 2: register the workflow

Look first whether the TRS has the tool already: registering it replaces it,
with all its versions.

```bash
curl -sS "$TRS_URL/tools/ga4gh-io-schema-demo"
```

Expected: an error with the status `404`. If it's there, add `--add-version` to
the next command to keep its other versions (see [Versions of the
demo](demo.md#versions-of-the-demo)). If it has the version `1.1.0` already,
compare it with your checkout, and skip the registration if nothing differs:

```bash
curl -sS "$TRS_URL/tools/ga4gh-io-schema-demo/versions/1.1.0/PLAIN_WDL/descriptor/demo.wdl" |
  diff - examples/demo/demo.wdl && echo "same workflow"
curl -sS "$TRS_URL/tools/ga4gh-io-schema-demo/versions/1.1.0/PLAIN_WDL/descriptor/ga4gh-io.schema.json" |
  diff - examples/demo/ga4gh-io.schema.json && echo "same schema"
```

On a TRS that others use for this demo, too, register it under an id of your own,
so that nobody replaces or deletes the entry of another: set `trs_tool_id`, and
a `title` that you recognise in the list of the page, in
`examples/demo/schema.overlay.json`, run `python examples/demo/build_schema.py`
(after `pip install -e ".[wdl]"`), and use this id in the commands below and this
title in step 4.

```bash
python examples/demo/register.py --trs-url "$TRS_URL" --revision "$(git rev-parse HEAD)"
curl -sS "$TRS_URL/tools/ga4gh-io-schema-demo/versions/1.1.0/WDL/files"
curl -sS "$TRS_URL/tools/ga4gh-io-schema-demo/versions/1.1.0/PLAIN_WDL/descriptor/demo.wdl"
```

Expected: the URL of the IO schema in the TRS; the files `demo.wdl`
(`PRIMARY_DESCRIPTOR`) and `ga4gh-io.schema.json` (`OTHER`); and the text of
the workflow, which is what a WES fetches.

If not:

- `401` or `403`: the token in `TRS_TOKEN` is missing, has expired or may not
  write tools; get a new one and set it as in step 1.
- "Refusing to send the token": `TRS_URL` must be an `https` URL.
- `400`: the TRS refuses the registration; the message says why. If it
  validates tool classes, the class `workflow` must exist (see
  [Prerequisites](demo.md#prerequisites) of the end-to-end demo).

### Step 3: start the page

```bash
make demo-remote
```

Expected, after the lines of Docker Compose:

```text
The demo is running: open http://127.0.0.1:8000/
TRS: https://trs.example.org/ga4gh/trs/v2
WES: https://wes.example.org/ga4gh/wes/v1
WES profile: none
WES token: sent to the WES
"Send to WES" on the page starts a run there.
Logs: make demo-logs. Stop: make demo-down.
```

Without a token, the fifth line is `WES token: none`; the token itself is never
printed. The command takes the settings from the shell only, not from a
`prototype/.env` file. Without `make`:

```bash
TRS_URL="${TRS_URL:?is not set}" WES_URL="${WES_URL:?is not set}" \
  docker compose -f prototype/compose.yaml up --detach --build --wait
```

This one also reads `prototype/.env`, if you have one, for what the shell
doesn't set, and may need `DEMO_UID` and `DEMO_GID` (see
[Testbed](testbed.md#run-it)).

For a token in a file (`WES_TOKEN_FILE`, a path inside the `host` container),
write an override file that mounts it, for example, `my-override.yaml` in the
root of the checkout. The path of the file on your machine is absolute, and the
user who runs `make` must be able to read it:

```yaml
services:
  host:
    volumes:
      - type: bind
        source: /absolute/path/to/wes-token
        target: /run/wes-token
        read_only: true
```

Name both files, because `make demo-remote` doesn't look for override files, and
unset `WES_TOKEN`, because the host refuses both:

```bash
unset WES_TOKEN
export WES_TOKEN_FILE=/run/wes-token
make demo-remote COMPOSE="docker compose -f prototype/compose.yaml -f my-override.yaml"
```

If not:

- `TRS_URL is not set` or `WES_URL is not set`: nothing was started; export
  the variable as in step 1. `sudo` drops the variables: use `sudo
  --preserve-env=TRS_URL,WES_URL,WES_TOKEN,WES_TOKEN_FILE,WES_PROFILE make
  demo-remote`, never the token itself on the command line.
- "The demo did not start", with an error of `form_host.py`: the host refuses
  a setting, for example, a token with an `http` WES URL, a URL with
  credentials in it, or both `WES_TOKEN` and `WES_TOKEN_FILE`. Correct it and
  run the command again.
- `address already in use`: pick other ports, as for `make demo`:
  `make demo-remote DEMO_PORT=18000 DEMO_TRS_PORT=18080`.

### Step 4: send the run

Open <http://127.0.0.1:8000/>, pick "I/O Schema demo 1.1.0 (WDL)", fill in the
form with the values of `examples/demo/values.json` (the URL of the reads, 20,
`proper_pairs`) and submit. Check the run request, then choose "Send to WES".

Expected: the id of the run and its state, for example, `QUEUED` or
`INITIALIZING`. The `workflow_url` in the request starts with your `TRS_URL`
(for Conquest, it is the GitHub repository, with the commit in
`workflow_engine_parameters`).

If not:

- "Can't list the workflows", with `401` or `403`: the TRS wants a token for
  reading, which the host doesn't send; use another TRS. With another reason: the
  container can't reach the TRS, although your machine can. For services on your own machine, see [Point it at a real TRS or
  WES](#point-it-at-a-real-trs-or-wes).
- The workflow isn't in the list: it isn't in this TRS; see step 2.
- `401` or `403` from the WES: the token in `WES_TOKEN` is missing, has expired
  or may not start runs. Set a new one as in step 1, and run `make demo-remote`
  again: the host reads the token only when it starts.
- `400` from the WES: it refuses the request, for example, because it doesn't
  run WDL 1.1. The page shows only the status; the reason is in the answer and
  the logs of the WES.
- An error about the URL of the primary descriptor, with the Conquest profile:
  the workflow wasn't registered by `register.py`; see step 2.

CORS plays no role: the host calls the TRS and the WES, not the browser.

### Step 5: follow the run and read its outputs

The page doesn't follow runs. Copy the id from it:

```bash
RUN_ID=paste-the-run-id-here
python examples/demo/conquest.py wait "$RUN_ID" --wes-url "$WES_URL" > run-log.json
ga4gh-io-schema outputs --schema examples/demo/ga4gh-io.schema.json --run-log run-log.json
```

`conquest.py wait` uses plain WES requests only, so it works with any WES. It
reads `WES_TOKEN` only. If your token is in a file, set it for this command, with
the path of the file on your machine:

```bash
WES_TOKEN="$(cat /absolute/path/to/wes-token)" \
  python examples/demo/conquest.py wait "$RUN_ID" --wes-url "$WES_URL" > run-log.json
```

Expected: the state every 10 seconds until the run ends (at most an hour,
unless you give another number of seconds with `--timeout`), then the normalised
outputs, with `"state": "COMPLETE"`, `"conformance": "conformant"`, and a URI
for each of `filtered_bam`, `filtered_bam_index`, `report` and `read_counts`.

If not:

- `"state": "EXECUTOR_ERROR"` or `"SYSTEM_ERROR"`: the run failed. `run-log.json`
  has the log of the run or links to it (`run_log`). If the WES couldn't fetch
  the workflow, its `workflow_url` isn't reachable from there, or needs a login:
  use a public TRS. If it couldn't fetch the reads or the image, it has no
  access to the addresses above.
- `"conformance": "non-conformant"`, with "a local path outside the output
  directory" under `unconverted`: the WES reports paths on its own disk. Name
  the directory and the URI under which the WES serves it, with `--local-dir`
  and `--output-dir` (see [Output normaliser](../tools/outputs.md)).
- "hasn't ended": the run took longer than the command waits. Run both commands
  again; the run goes on meanwhile.
- `401` while waiting: the token has expired. Set a new one and run the command
  again; the run goes on meanwhile.

### Step 6: clean up

Wait until the run has ended: until then, the WES may still fetch the workflow
from the TRS, also if `conquest.py wait` gave up. Then stop the stack, and remove
the tool from the TRS if you registered it in step 2 and nobody else uses it. This deletes all versions of the tool:

```bash
make demo-down
printf 'Authorization: Bearer %s' "$TRS_TOKEN" |
  curl -sS -X DELETE -H @- "$TRS_URL/tools/ga4gh-io-schema-demo"
```

Expected: the id of the tool, `"ga4gh-io-schema-demo"`. To delete only the
version that you added, put `/versions/1.1.0` after the id of the tool. With a
TRS that needs no token, leave out the line with `printf` and `-H @-`. `401` or
`403` means that the token has expired (set a new one as in step 1, and repeat) or may
not delete the tool. The run and its outputs stay at the WES, for as long as it
keeps them.

Once the tool is gone, drop the settings and the log:

```bash
unset TRS_URL WES_URL TRS_TOKEN WES_TOKEN WES_TOKEN_FILE WES_PROFILE
rm -f run-log.json
```

### What was tested

On one machine, with services started for the test, in January 2027:

- TRS-Filer (branch `dev`, commit `a3a9310`, without authentication): steps 2
  and 6, deleting the whole tool.
- [Toil](https://github.com/DataBiosphere/toil) 9.6.0 as the WES: steps 4 and 5,
  up to `COMPLETE` and conformant outputs (with `--local-dir` and
  `--output-dir`), with the host run without Docker. Toil's server needed two
  local changes: it accepts only WDL `draft-2` and `1.0` (and answers `400` to
  `1.1`), and it passes an option to its WDL runner that the runner refuses.
- `make demo-remote` with both in containers: up to the id and the state of the
  run, and the WES fetched the workflow from TRS-Filer. That container had
  nothing to run the tasks with, so the run failed there, as expected.
- The Conquest profile: the run request built from the entry in TRS-Filer, not
  sent.
- A deployed TRS-Filer, for reading only, with `make demo-remote`: the list of
  workflows, the IO schema and the run request of version `1.0.0` of the demo.

Not tested: runs on deployed services, access tokens with a real service (only with mock
servers, in the tests), and a real Conquest instance.

## What it doesn't do

- **No outputs of runs:** it stops at the run request (or the run id and
  state); it doesn't follow a run or show its outputs. The Outputs tab shows
  [mock outputs](testbed.md#mock-outputs), which one seeded workflow has.
  The [end-to-end demo](demo.md) normalises the outputs of a run with the
  [output normaliser](../tools/outputs.md).
- **Small workflows:** the stub serves the WDL demo and small seeded
  workflows in CWL, Nextflow (two, one with a sample sheet) and Snakemake,
  each a single file; none of them is run.
- **No security:** no authentication of its users, no TLS, no credentials
  sent to a TRS, and none to a WES unless `WES_TOKEN` or `WES_TOKEN_FILE`
  is set; the ports are bound to `127.0.0.1`. Keep it there: with a token,
  anyone who can reach the page submits runs under the token's identity.
- **No persistence and no service registry:** the TRS and the WES are
  given by URL; nothing is stored, apart from the colour scheme that you
  pick, in your browser.

## Test it

CI's job "End-to-end test" starts the stack and runs
`tests/test_prototype_e2e.py`, which takes the path above twice: over the
host's HTTP API, as the page does, and in a browser (Chromium, driven by
Playwright), as a user does; it also gets the run requests of the seeded
workflows and the mock outputs, looks at the outputs by their viewers (also
with a hostile report, table and file name), fills in the sample sheet as a
table, switches the tabs and the colour scheme, and edits files of the checkout
while the stack runs (and restores them). Locally:

```bash
pip install -e ".[e2e]"
playwright install chromium
make demo
PROTOTYPE_URL=http://127.0.0.1:8000 \
  pytest -m e2e --no-cov tests/test_prototype_e2e.py
make demo-down
```

Without `PROTOTYPE_URL`, `pytest` skips these tests; without Playwright, it
skips the browser test (in CI, `PROTOTYPE_REQUIRE_BROWSER=1` makes that a
failure). `PROTOTYPE_BROWSER_CHANNEL=chrome` uses an
installed Chrome instead of Playwright's Chromium.

## Layout

All parts are in `prototype/` (see its `README.md`): the TRS stub in
`trs-stub/`, the host of the form and the page in `host/` ([Form proof of
concept](form.md)), and `Dockerfile` and `compose.yaml`; the `Makefile` at
the root has the short commands. The containers mount `examples/`
of the checkout read-only. The image, from `python:3.13-alpine` (pinned to
a digest) with this package and the versions of `uv.lock` installed, runs
as an unprivileged user, with the files it copies readable for that user
whatever the umask of the checkout; `make demo` runs both as the user
running it instead (`DEMO_UID` and `DEMO_GID` without `make`), so that they
can read the mount if only that user can. The containers are read-only,
without capabilities, and their ports are bound to `127.0.0.1`. The root
`.dockerignore` keeps the build context
to the files that the image needs.

## TRS stub

`prototype/trs-stub/trs_stub.py` stands in for a tool registry. It serves
the workflow of the [end-to-end demo](demo.md) and its IO schema over the
TRS v2 API, following the [publishing convention](trs.md#publishing-convention)
of the profile. It needs Python and nothing else, not even this package:

```bash
python prototype/trs-stub/trs_stub.py
```

Then open <http://127.0.0.1:8080/ga4gh/trs/v2/tools>. Options:

- `--workflow DIR` (repeatable): a directory with an IO schema,
  `ga4gh-io.schema.json`, and the primary descriptor, at the
  `primary_descriptor_path` of the schema's [workflow
  block](../specification/identity.md#the-workflow-block), which must be a
  file name (no directories); the default is `examples/demo/`. The block
  gives the ids of the tool and the version (`trs_tool_id`,
  `trs_version_id`), the descriptor type and its version. Versions of the
  same tool id are served as one tool; two directories for the same tool
  version are an error. Without `--workflow` and `--workflows-dir`, the
  stub serves `examples/demo/`.
- `--workflows-dir DIR` (repeatable): a directory whose subdirectories
  with a `ga4gh-io.schema.json` are workflows, as for `--workflow`, in the
  order of their names (e.g., `examples/workflows/`).
- `--reload`: read the files again on every request, so that edits, and
  new directories under `--workflows-dir`, show without a restart. A
  workflow that can't be read then, or that is a tool version served
  already, is left out and reported on standard error, also at the start
  (without `--reload`, it is an error). The stack runs the stub with
  `--workflow examples/demo --workflows-dir examples/workflows --reload`.
- `--host` and `--port`: the address to bind; the default is
  `127.0.0.1:8080`.

It implements these requests, under `/ga4gh/trs/v2`:

| Request | Response |
| --- | --- |
| `GET /tools` | The tools, each with its versions. |
| `GET /tools/{id}` | One tool. |
| `GET /tools/{id}/versions` | The versions of a tool. |
| `GET /tools/{id}/versions/{version_id}` | One version, with its descriptor type and version. |
| `GET .../{version_id}/{type}/files` | The primary descriptor (`PRIMARY_DESCRIPTOR`) and the IO schema (`OTHER`), with their paths. |
| `GET .../{version_id}/{type}/descriptor` | The primary descriptor as a `FileWrapper`, with the SHA-256 checksum of the file (for the demo, the one that `x-ga4gh-workflow.checksum` names). |
| `GET .../{version_id}/{type}/descriptor/{relative_path}` | A file by its path, e.g., `ga4gh-io.schema.json`, as a `FileWrapper`. |
| `GET .../{version_id}/PLAIN_{type}/descriptor[/{relative_path}]` | The same files as plain text. |

Any other `GET` is `404` with a TRS `Error`; other methods get the default
error pages of Python's `http.server`. The stub doesn't implement the other
read endpoints of TRS (service info, tool classes, containerfiles, tests),
query parameters (filters and paging of `/tools`, `?format=zip` of `files`:
they are ignored), any writes, or more than one descriptor type per tool
version. It serves the files byte for byte, without checking the schema
against the profile or the checksum against the descriptor: that is the
client's job (steps 2 and 3 of the [guide for portals and
clients](portals.md#guide-for-portals-and-clients)). The `url` fields are
built from the `Host` header of the request.

The host of the [form proof of concept](form.md) lists the workflows of the
stub and loads their schemas from it (`--trs-url`), or loads one schema from
its URL:

```bash
python prototype/host/form_host.py --schema \
  http://127.0.0.1:8080/ga4gh/trs/v2/tools/ga4gh-io-schema-demo/versions/1.1.0/WDL/descriptor/ga4gh-io.schema.json
```

`tests/test_trs_stub.py` tests the endpoints and that the host loads the
schema from the stub.
