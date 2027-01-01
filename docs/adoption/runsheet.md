# Runsheet

How to present the [live demo](testbed.md) in about ten minutes: what to
prepare, what to show and say at each step, what the screen shows, and
what to do if a step fails. The demo runs on the presenter's laptop, from a
checkout of this repository, without a network once the image is built.

## Before the session (15 minutes, the day before or earlier)

1. In a fresh clone (or `git pull` in yours, on a clean working tree:
   `git status` lists nothing), build and start the demo once, so that the
   image is built while there is a network:

    ```bash
    git clone https://github.com/elixir-cloud-aai/ga4gh-io-schema.git
    cd ga4gh-io-schema
    make demo
    ```

    Expected: the last lines say `The demo is running: open
    http://127.0.0.1:8000/`. If a port is taken, use `make demo
    DEMO_PORT=18000 DEMO_TRS_PORT=18080` and the new port everywhere below.

2. Open <http://127.0.0.1:8000/> and go through the steps below once,
   with the edits, and undo them (step 9).
3. Open these in tabs, in this order: the page; the
   [testbed](testbed.md) page (the table of parts, as a backup slide); and
   an editor with `examples/workflows/greetings-nextflow/ga4gh-io.schema.json`,
   `examples/workflows/report-snakemake/ga4gh-io.schema.json` and
   `examples/workflows/word-count-cwl/wc.cwl`.
4. Keep `examples/demo/values.json` at hand: the URL of the reads is long
   to type: copy it from the file.
5. Stop the stack with `make demo-down`. The image stays: `make
   demo-start` starts it again in seconds, without building and without a
   network.

## On the day (5 minutes before)

1. `make demo-start` in the checkout (or `make demo`, with a network),
   with the ports of the preparation if you changed them (e.g., `make
   demo-start DEMO_PORT=18000 DEMO_TRS_PORT=18080`). Expected: "The demo
   is running", with the URL to open.
2. Reload the page: the list "Workflow in TRS" has five workflows.
3. Zoom the browser to 125–150% for the room; close other tabs and
   notifications.
4. Pick the colour scheme for the room with the buttons in the header: for
   example, "Light" for a projector in a bright room. The browser remembers
   it; "System" goes back to the scheme of the laptop.

## The demo (10 minutes)

| Time | Step | What to do | What the screen shows | What to say |
| --- | --- | --- | --- | --- |
| 0:00 | 1. The portal | Show the page, open the list "Workflow in TRS" in the header. | The tabs Inputs (open) and Outputs, a banner (no WES, nothing is sent) and five workflows: the WDL demo, one workflow each in CWL and Snakemake (SMK), and two in Nextflow (NFL). | The page plays a portal that knows a TRS and nothing about any workflow. The list is `GET /tools` of a TRS stub. |
| 1:00 | 2. Discovery | Pick "I/O Schema demo 1.1.0 (WDL)". | The form: aligned reads, a slider for the mapping quality, radio buttons for the read filter ([screenshot](../assets/prototype/form-errors.png)). | The host found `ga4gh-io.schema.json` next to the descriptor by the publishing convention, validated it against the profile, and checked that it names this tool version and the checksum of `demo.wdl`. TRS needed no change. |
| 2:30 | 3. Validation | Paste the reads URL, set the mapping quality to 61, Submit. | Under the slider: "The minimum mapping quality is a whole number from 0 to 60"; no run request. | The rules and the message come from the workflow's author, in the schema; the portal has none of its own. |
| 3:30 | 4. Run request | Set 20, pick `proper_pairs`, Submit. | The WES run request: `workflow_params` with names like `io_schema_demo.min_mapq`, `workflow_type` `WDL`, `workflow_url` the TRS URL of `demo.wdl` ([screenshot](../assets/prototype/run-request.png)). | The engine binding for WDL qualified the names; the user never chose a workflow type or wrote engine parameters. It isn't sent: there is no WES in the demo. |
| 4:30 | 5. Other languages | Pick "Greetings 1.0.0 (NFL)", put three names in, pick `fr`, tick "Shout", Submit. Then pick "Little report", "Count words" and "Sample sheet" briefly. | A text area (one name per line), radio buttons, a slider, a checkbox, "Advanced"; the run request with plain Nextflow parameters ([screenshot](../assets/prototype/greetings.png)). The report has a date picker and a colour picker; Count words a file field and a dropdown; Sample sheet a file field for the URL of a CSV sample sheet, or a table to fill in (see [the optional step](#optional-fill-in-a-sample-sheet)). | Same form, same host, four languages; the bindings differ (WDL qualifies names, CWL turns files into `File` objects), the schema keywords don't. |
| 6:00 | 6. Play: change the form | In the editor, in the Greetings schema, under `"times"`, change `"maximum": 5` to `"maximum": 10` and `"x-ga4gh-ui-widget": "slider"` to `"x-ga4gh-ui-widget": "number"` (see [the edits](#the-edits)). Save, reload the page, pick "Greetings". | "How many times" is a number field now, and 9 is accepted. | The schema is the contract: the author edits it, every portal follows. No rebuild, no restart. |
| 7:00 | 7. Play: change an output viewer | Pick "Little report", open the tab Outputs, point at the table "Word counts (CSV)". In the editor, in the Little report schema, under `"summary"`, change `"x-ga4gh-ui-widget": "table-viewer"` to `"x-ga4gh-ui-widget": "custom:text-viewer"` (see [the edits](#the-edits)). Save, reload the page. | First, under a banner that says "Mock data", the report in a frame, the table, a plot and a download link for the log ([screenshot](../assets/prototype/outputs.png)). After the edit, instead of the table: "There is no viewer for this file here, only a download." and the link "Download summary.csv"; the other outputs are as before. | No workflow ran: the files are made up. The schema also suggests how to show each output, and the author can change that. This page doesn't know the new viewer, so it falls back to a safe download; a client that knows it could show the text. |
| 8:15 | 8. Play: drift | At the end of `wc.cwl`, add the line `# changed`. Save, pick "Count words". | "The schema may not match the workflow: x-ga4gh-workflow.checksum (sha-256) is …, but the primary descriptor has …"; no form ([screenshot](../assets/prototype/drift.png)). | The schema names the checksum of the descriptor it describes; when the workflow changes and the schema doesn't, the client refuses it instead of rendering a wrong form. |
| 9:00 | 9. Wrap up | Undo the three edits (or `git checkout -- examples/workflows`), reload. Show the testbed page's table of parts. | The forms are back. | Real: the profile, validator, workflow block check, request builder, form. Mocked: the TRS, and the outputs of "Little report" (step 7). Absent: a WES and runs. What we ask the work stream: see the [open questions](../roadmap.md#open-questions). |

Afterwards: `make demo-down`, and `git status` to check that nothing is
left changed (`git checkout -- examples/workflows` restores the files;
`git clean -fd examples/workflows` deletes copied workflows).

### Optional: fill in a sample sheet

If there are two more minutes, after step 5:

1. Pick "Sample sheet 1.0.0 (NFL)" and choose "Fill in a table". The screen
   shows a table with the columns Sample, Reads 1, Reads 2 and
   Strandedness, and one empty row.
2. Enter `S 1` as the sample and
   `https://data.example.org/S1_1.fastq.gz` as Reads 1, choose `auto`,
   Submit. Under the sample: "A sample name has only letters, digits, dots,
   underscores and dashes".
3. Change the sample to `S1`, Submit. The run request has `"input":
   "samplesheet.csv"`, and under it the attached file, with a header and
   one row ([screenshot](../assets/prototype/samplesheet.png)).

What to say: the author described the columns once, in the schema; the
portal turns that into a table, checks the cells and writes the file that
the workflow reads, by the rules of the profile. Use made-up rows only: the
cells become part of the request.

### Optional: untrusted outputs

If there is another minute, in step 7, before the edit: point at
`<b>markup</b>` in the table, which is text, and at "No script ran in this
report." at the end of the report.

What to say: the page treats every file as untrusted, whatever viewer the
schema suggests.

### The edits

Step 6, in `examples/workflows/greetings-nextflow/ga4gh-io.schema.json`,
the input `times` before:

```json
"minimum": 1,
"maximum": 5,
"default": 1,
"x-ga4gh-ui-widget": "slider"
```

and after:

```json
"minimum": 1,
"maximum": 10,
"default": 1,
"x-ga4gh-ui-widget": "number"
```

Only the two values change: keep the commas and quotes, or the workflow
drops out of the list until the file is valid JSON again.

Step 7, in `examples/workflows/report-snakemake/ga4gh-io.schema.json`, the
output `summary` before:

```json
"x-ga4gh-ui-widget": "table-viewer",
"x-ga4gh-output-glob": "results/summary.csv"
```

and after:

```json
"x-ga4gh-ui-widget": "custom:text-viewer",
"x-ga4gh-output-glob": "results/summary.csv"
```

Keep the prefix `custom:`: the profile has no viewer for text, and rejects
names that it doesn't know without the prefix (see [Output
viewers](../specification/widgets.md#output-viewers)). Step 8, the last line
of `examples/workflows/word-count-cwl/wc.cwl`:

```text
# changed
```

## If something fails

| Symptom | Likely cause | What to do |
| --- | --- | --- |
| `make demo` stops with `address already in use` | Port 8000 or 8080 is taken (a local TRS-Filer, a port forward, an earlier stack of another checkout). | `make demo DEMO_PORT=18000 DEMO_TRS_PORT=18080`, then use port 18000. |
| `make demo` fails while building, e.g., can't pull `python:3.13-alpine` or reach PyPI | No network. | If the image was built before: `make demo-start`. Otherwise use a network (e.g., a phone hotspot) for the build; it takes a minute or two. Without one: show the screenshots of the [prototype](prototype.md#walkthrough) page and this page. |
| `make: command not found` | No `make` (e.g., on Windows). | `docker compose -f prototype/compose.yaml up --detach --build --wait` (offline, after a build: `up --detach --no-build --pull never --wait`), and `docker compose -f prototype/compose.yaml down` to stop. |
| `docker: command not found`, or the daemon isn't running | Docker isn't installed or not started. | Start Docker Desktop (or the daemon) and run `make demo` again. Without Docker: `pip install -e .` in the checkout, then, in two terminals, `python prototype/trs-stub/trs_stub.py --workflow examples/demo --workflows-dir examples/workflows --reload` and `python prototype/host/form_host.py --trs-url http://127.0.0.1:8080/ga4gh/trs/v2 --mock-outputs-dir examples/workflows`. |
| The page says `Can't list the workflows of http://trs-stub:8080/…` | The stub isn't up (yet), or crashed. | `make demo-logs` to see why; `make demo-down` and `make demo` to restart. |
| A workflow is missing from the list | Its schema isn't valid JSON after an edit, or two directories have the same tool id. | `make demo-logs` names the file; undo the edit (`git checkout -- examples/workflows`) and reload. |
| "The schema may not match the workflow" for a workflow you didn't mean to change | A descriptor was edited and not restored. | `git checkout -- examples/workflows`, or `make demo-checksums` to accept the edit. |
| An edit doesn't show | The page wasn't reloaded, or the file wasn't saved, or the edit is in the image, not in `examples/` (e.g., `prototype/`). | Save, reload the page and pick the workflow again. Changes to `prototype/` need `make demo` (rebuild). |
| The Outputs tab still shows the table after step 7 | The page wasn't reloaded, the file wasn't saved, or another output than `summary` was edited. | Save, and reload the page: the workflow and the tab stay open. |
| After step 7, "Can't load the workflow from …: the schema doesn't comply with the profile" instead of the form and the outputs | The new viewer has no `custom:` prefix, or a typo in the prefix (one after it still gives the download). | Correct it (see [the edits](#the-edits)), or undo it with `git checkout -- examples/workflows/report-snakemake`, and reload. If "Little report" is missing from the list, the file isn't valid JSON (see above). |
| The page is blank or the form doesn't render | The browser blocks scripts, or an old cache. | Hard reload (Ctrl+Shift+R); try another browser (Chrome, Firefox). The host's API works without a browser: `curl http://127.0.0.1:8000/api/config`. |
| The page has no colours | The browser is older than Chrome 123, Firefox 120 or Safari 17.5. | Update it, or use another one. The page works without its colours. |
| The list of workflows is empty or lacks some, and `make demo-logs` shows "Permission denied"; or `/api/outputs` answers "Can't read the mock outputs" | The checkout isn't readable by other users (e.g., a umask of 077), and the stub and the host run as another user than the owner of the checkout: started with `docker compose` without `DEMO_UID`, or with rootless Docker. | `make demo` as the owner of the checkout (with rootless Docker: `make demo DEMO_UID=0 DEMO_GID=0`, because root in the container is you), or `chmod -R a+rX examples` in the checkout and reload the page. |
| A copied workflow stays in the list after `git checkout -- examples/workflows` | New directories aren't tracked, so `git checkout` leaves them. | `git status` lists them; delete them, or `git clean -fd examples/workflows` (this deletes every untracked file there). |
