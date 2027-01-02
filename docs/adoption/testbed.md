# Testbed

The live demo of the profile is the [prototype](prototype.md) of this
repository: a TRS stub that serves the demo workflow and four seeded
workflows, the host of a generic form, and the WES run request that the
form builds. Everything it needs is in the repository, and it runs on one
laptop. It is a proof of concept, not an implementation within a real
stack, and it is self-contained: anybody who checks out the repository can
run it on their own, without tokens, accounts or deployed services, and
play around with it.

This page describes the testbed as a whole: how to run it, how to play
around with it, its parts, what is real and what is mocked, and its
limits. The [prototype](prototype.md#walkthrough) page walks through the
demo step by step, the [runsheet](runsheet.md) is the script for
presenting it in about ten minutes, and the
[evaluation](prototype-evaluation.md) says what it showed about the
profile.

## Run it

**Prerequisites:**

- Git, and Docker with Docker Compose v2 (`docker compose`). CI runs the
  stack on GitHub's `ubuntu-latest` runner (the `ubuntu-26.04` image in
  November 2026), with the Docker Engine and Compose that it ships; any
  recent Docker with Compose v2 should do.
- `make` (GNU Make, or the `make` of macOS), or type the Compose command
  that step 2 names.
- Ports `8000` and `8080` free on `127.0.0.1`, or two other ports (see
  step 2).
- A web browser.
- Network access for the first build: it pulls `python:3.13-alpine` and
  installs this package from the checkout, with the versions of its
  dependencies locked in `uv.lock`, from PyPI. Once the image is built, the stack runs offline.

**Steps,** from any directory:

1. Clone the repository and enter it:

    ```bash
    git clone https://github.com/elixir-cloud-aai/ga4gh-io-schema.git
    cd ga4gh-io-schema
    ```

2. Build the image, start the stack and wait until it is healthy (the
   first build takes a minute or two):

    ```bash
    make demo
    ```

    It prints the URL of the page when the stack is up. Without `make`:

    ```bash
    TRS_URL= WES_URL= WES_PROFILE= WES_TOKEN= WES_TOKEN_FILE= docker compose -f prototype/compose.yaml up --detach --build --wait
    ```

    The empty variables make sure that values of your shell or of a
    `prototype/.env` file don't point the stack at another TRS or WES,
    change the run requests or pass a token to the host (see [Point it at a real
    TRS or WES](prototype.md#point-it-at-a-real-trs-or-wes)); `make demo`
    does the same. `make demo` also runs the TRS stub and the host as your
    user, so that they can read `examples/` even if only you can read the checkout
    (e.g., cloned with `umask 077`); without `make`, put
    `DEMO_UID=$(id -u) DEMO_GID=$(id -g)` in front of the command in that
    case.

    If a port is in use (e.g., port 8080 by a local TRS-Filer or a port
    forward), Compose stops with `address already in use`. Pick other
    ports (without `make`, set `DEMO_PORT` and `DEMO_TRS_PORT` in the
    environment of `docker compose`):

    ```bash
    make demo DEMO_PORT=18000 DEMO_TRS_PORT=18080
    ```

    The host reaches the stub inside the stack, so the demo doesn't change;
    open the page on the new port (here <http://127.0.0.1:18000/>).

3. Open <http://127.0.0.1:8000/> and follow the
   [walkthrough](prototype.md#walkthrough): pick "I/O Schema demo 1.1.0
   (WDL)"; a mapping quality of 61 gives the schema's error message, 20
   with `proper_pairs` gives the run request. Then pick the [seeded
   workflows](#the-seeded-workflows).

4. Stop the stack and remove its containers and network:

    ```bash
    make demo-down
    ```

    `make demo-start` starts it again from the image that `make demo` built,
    without building, so without a network. `make demo-clean` removes the
    image too (the next `make demo` builds it
    again). While the stack runs, `make demo-logs` follows the logs of its
    two services, `trs-stub` and `host`. `make` alone lists the targets.

## The seeded workflows

Besides the WDL demo, the stub serves small workflows in each other
language of the profile, from `examples/workflows/`: one each in CWL and
Snakemake, and two in Nextflow, one of them with a sample sheet. Each is a
directory with its primary descriptor, its IO schema
(`ga4gh-io.schema.json`) and example input values (`values.json`, which the
stub doesn't serve):

| In the list | Directory | Language | What the form shows |
| --- | --- | --- | --- |
| I/O Schema demo 1.1.0 (WDL) | `examples/demo/` | WDL 1.1 | A file reference with an example, a slider with bounds and an error message, radio buttons. |
| Count words 1.0.0 (CWL) | `examples/workflows/word-count-cwl/` | CWL v1.2 | A required file reference (`https` only), a dropdown with a default. The run request has the file as a CWL `File` object. |
| Greetings 1.0.0 (NFL) | `examples/workflows/greetings-nextflow/` | Nextflow DSL2 | A list of names, one per line, each checked by a pattern, with an error message; radio buttons; a slider; a checkbox; a hidden input under "Advanced". |
| Little report 1.1.0 (SMK) | `examples/workflows/report-snakemake/` | Snakemake | A text with a length limit and an error message, a date picker, a text area, a colour picker. The workflow counts the words of the notes; its schema declares four outputs, which have [mock files](#mock-outputs). |
| Sample sheet 1.0.0 (NFL) | `examples/workflows/samplesheet-nextflow/` | Nextflow DSL2 | An nf-core-style sample sheet (CSV) with the columns `sample`, `fastq_1`, `fastq_2` and `strandedness`, described by `x-ga4gh-tabular-schema` (see [Tabular data](../specification/keywords.md#tabular-data-and-cloud-sovereignty)). The form takes the URL of a sheet, or its rows in a table generated from the hint, which become a file attached to the run request (see [Sample sheets](form.md#sample-sheets)); the example values point at `samplesheet.csv` of the directory on the `dev` branch, whose FASTQ URLs are public test data of nf-core, pinned to a commit. The workflow reads only the sheet, never the FASTQ files. |

The form, the host and the stub have no code for any of these workflows or
languages: everything that the page shows comes from the IO schemas.

### Mock outputs

No workflow runs in the testbed. "Little report" has mock outputs instead,
which stand in for those of a run, one for each output that its schema
declares:

| Output | Media type | Viewer hint | Mock file |
| --- | --- | --- | --- |
| `report` | `text/html` | `html-viewer` | `results/report.html`, with the plot as a `data:` image and a script, which a sandbox keeps from running |
| `summary` | `text/csv` | `table-viewer` | `results/summary.csv`, with markup in cells, which clients escape |
| `plot` | `image/png` | `custom:image-viewer`: the vocabulary has no viewer for images ([#158](https://github.com/elixir-cloud-aai/ga4gh-io-schema/issues/158)), and clients that don't know a custom widget offer a download | `results/plot.png` |
| `log` | `text/plain` | None: offered for download | `results/log.txt` |

In `examples/workflows/report-snakemake/`:

- `mock-outputs/` holds the files, as in the output directory of a run.
  They are what the `Snakefile` wrote in a run on a laptop (Snakemake 8.30.0)
  with the made-up values of `mock-values.json`.
- `mock-outputs.json` is the [normalised outputs
  object](../specification/outputs.md#the-normalised-outputs-object) that the
  [output normaliser](../tools/outputs.md) gives for these files, with
  `https://mock-run.example.org/outputs` as the output directory.

The host serves both from the checkout, on every request, with its own URLs
in the object (see [the host's API](form.md#mock-outputs)). The tab
[Outputs](http://127.0.0.1:8000/?tool=io-schema-report&version=1.1.0&type=SMK#outputs)
of the page shows them by their viewer hints (see [step 6 of the
walkthrough](prototype.md#6-look-at-the-outputs-mock-data)). They don't
depend on what you enter in the form.

## Play around

The stub reads the workflows from the checkout, which is mounted read-only
into its container, on every request (`--reload`), and the host reads the
[mock outputs](#mock-outputs) the same way. Edits show when you
reload the page, without a rebuild or a restart:

- **Change the form:** in
  `examples/workflows/greetings-nextflow/ga4gh-io.schema.json`, set the
  `maximum` of `times` to `10`, or its `x-ga4gh-ui-widget` from `slider` to
  `number`; change the `title` of an input; or add a language to the
  `enum` of `language`. Save, reload the page and pick "Greetings" again.
- **Change a rule and its message:** change the `pattern` or the
  `x-ga4gh-error-message` of `names`, and submit a name that breaks it.
- **Add an input:** add a property to `properties` of `inputs`, e.g.,
  `"punctuation": {"type": "string", "title": "Punctuation", "enum": ["!", "."], "default": "!"}`,
  and see it in the form and in `workflow_params`.
- **Break the schema:** give an input an `x-ga4gh-` keyword that the
  profile doesn't have, e.g., `"x-ga4gh-colour": "red"`: the page reports
  that the schema doesn't comply with the profile and shows no form. A
  file that isn't JSON makes the workflow disappear from the list;
  `make demo-logs` shows why.
- **Change the workflow, see drift:** edit a primary descriptor, e.g., add
  a comment line to `examples/workflows/word-count-cwl/wc.cwl`. Its
  checksum no longer matches the one that the schema names, and the host
  refuses the schema ("The schema may not match the workflow"). Set the
  checksums again with `make demo-checksums` (or
  `python3 examples/demo/checksums.py`), and the form is back.
- **Add a workflow:** copy a directory under `examples/workflows/`, change
  `trs_tool_id` in the `x-ga4gh-workflow` of its schema, and reload: it is
  in the list. Of two directories with the same tool id and version, the
  second is left out, and the logs say so.

The schema of the WDL demo (`examples/demo/`) is generated by
`examples/demo/build_schema.py` and checked by the tests: play with the
seeded workflows instead. When you're done, restore the checked-in files
with `git checkout -- examples/`, and delete copied workflows (`git
clean -fd examples/workflows` deletes every untracked file there); broken
or duplicate workflows are left out also when the stack starts again.
The tests (`tests/test_seeded_workflows.py`) check that the seeded schemas
comply, that their checksums are current, that their values give run
requests, and that the mock outputs are those that the schema declares.

## The parts

| Part | Where | What it does | Real or mocked |
| --- | --- | --- | --- |
| Profile | `schemas/` | The meta-schema and vocabularies that the IO schema is validated against. | Real: the schemas of version 0.3.0. |
| Demo workflow | `examples/demo/demo.wdl` | A WDL 1.1 workflow that filters, sorts and indexes aligned reads and writes a report. | Real, but never run by the testbed. |
| IO schema | `examples/demo/ga4gh-io.schema.json` | The inputs and outputs of the workflow, generated by `build_schema.py` from the output of [`convert wdl`](../tools/convert-wdl.md) and `schema.overlay.json`. | Real. |
| Seeded workflows | `examples/workflows/` | Small workflows in CWL, Nextflow (two, one with a sample sheet) and Snakemake, with an IO schema written by hand (see [The seeded workflows](#the-seeded-workflows)). | Real descriptors and schemas, but never run by the testbed. |
| Mock outputs | `examples/workflows/report-snakemake/`, served and shown by `host` | Files and a normalised outputs object that stand in for a run of "Little report", in the Outputs tab (see [Mock outputs](#mock-outputs)). | Mocked. |
| TRS stub | `prototype/trs-stub/trs_stub.py`, service `trs-stub` | Serves the tool `ga4gh-io-schema-demo`, version `1.1.0`, descriptor type `WDL`, with two files from `examples/demo/`: the primary descriptor `demo.wdl` and the IO schema `ga4gh-io.schema.json` (type `OTHER`, by the [publishing convention](trs.md#publishing-convention)); and each seeded workflow the same way. It reads the files of the checkout on every request. | Mocked: a few read endpoints of TRS v2, not a TRS implementation (see [TRS stub](prototype.md#trs-stub)). |
| Form host | `prototype/host/`, service `host` | Lists the workflows of a TRS (`--trs-url`), finds and fetches the IO schema of the one picked, validates it against the profile, checks its workflow block (ids, descriptor type, checksum of the primary descriptor; see [workflow block check](../tools/verify.md)), renders the form, reports wrong values with the schema's messages, and builds the WES run request. | Real: the validator, the workflow block check and the request builder of the `ga4gh-io-schema` package, and the [form proof of concept](form.md) of this repository. |
| WES run request | Shown next to the form (under it on narrow screens) | `workflow_params` from the engine binding of the language (for WDL, names qualified with the workflow name), `workflow_type` and `workflow_type_version` from the workflow block, and the TRS URL of the plain primary descriptor as `workflow_url`; for a sample sheet filled in as a table, also the attached file. | Real, but not sent. |
| WES | Not part of the testbed | With `WES_URL` set, the host offers "Send to WES" and posts the request to `POST /runs`; without it, nothing is sent, and the page says so. | Absent. |

The run request for the values of the walkthrough:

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

## Real and mocked

- **Real:** the profile, its schemas, the validator, the converters (which
  produced the IO schema of the WDL demo), the workflow block check, the
  request builder, and the form. They are the same code that the package
  and its tests use.
- **Mocked:** the TRS. The stub implements the few read endpoints that a
  client needs to find a workflow and its IO schema, and nothing else (no
  writes, no service info, no paging). The outputs of "Little report" are
  mocked too: checked-in files, the same whatever you enter in the form (see
  [Mock outputs](#mock-outputs)). The viewers that show them are real code
  of the page.
- **Absent:** a WES and a workflow run. The testbed stops at
  the run request. The run log in `examples/demo/expected/run-log.json`
  isn't a recorded run: it is written from the source code of a WES
  implementation, for the tests of the [output
  normaliser](../tools/outputs.md).

## Limits

- **No authentication, no TLS, no deployed services:** the ports are bound
  to `127.0.0.1`, and the TRS is a stub. The demo says nothing about how
  the profile works with access control or with real registries.
- **Small workflows, one file each:** one or two workflows per language,
  each a single primary descriptor. The seeded workflows are written for the
  demo, and their schemas by hand, not by the converters. Multi-file
  workflows and the converters of CWL, Nextflow and Snakemake are tested
  in the package, not in the testbed.
- **No runs:** the testbed shows that an IO schema is enough to get from a
  workflow in TRS to a valid WES run request, not that a WES runs it or
  that the outputs of a run fit the schema: the mock outputs were made to
  fit.

For the conclusions, this means: they hold for discovering, checking and
rendering an IO schema and for building run requests; they are not
evidence for execution, outputs, security in deployment or real-world
workflows (see [Limits of the
prototype](prototype-evaluation.md#limits-of-the-prototype)).

## How it is tested

CI's job "End-to-end test" runs the same stack from a fresh checkout
(`make demo`) and `tests/test_prototype_e2e.py`, which takes the path of
the walkthrough over the host's HTTP API and in a browser (Chromium,
driven by Playwright): the list of workflows, the IO schema, the error
message for a mapping quality of 61 and the run request above. It also
gets the run request of each seeded workflow from its example values and the
mock outputs, looks at them in the Outputs tab, and edits a schema and mock
files of the checkout while the stack runs, as in [Play
around](#play-around). To run it locally, see [Test
it](prototype.md#test-it).

To go on from the testbed to a real run, start the same page with a TRS and a
WES of your own (`make demo-remote`): see [Run it against a real TRS and
WES](prototype.md#run-it-against-a-real-trs-and-wes). A demo of the profile
with deployed services, for example, the components of a platform, is out of
scope here; the [end-to-end demo](demo.md) is a guide
for adopters, not part of the testbed.
