# ELIXIR On-Cloud

[ELIXIR On-Cloud](https://docs.elixir-on.cloud/) is a federation testbed
and toolkit: open-source implementations of the GA4GH Cloud APIs, and
patterns for running them together, which ELIXIR Nodes deploy and test
across their own infrastructure. It is not a production service. Its
testbed uses IO schemas along the whole lifecycle that the
[Adoption](index.md) page summarises: a user picks a workflow in a tool
registry, fills in a form built from its IO schema in a web portal, and
reads the outputs of the run by the titles and viewer hints of the schema.
This page describes what the testbed does with the profile and where its
own documentation is; it is a description of one adopter, not part of the
profile, and the profile doesn't depend on any of the software named here.

!!! warning "In development"
    The forms and output views are on development versions: the portal
    runs a development build of Krini, with Cloud Components from an
    integration branch that isn't on their default branch or in a release
    yet (see [Status](#status)). Details may change before the releases.

## The services

| Step | Service | What it does with the IO schema |
| ----- | ----- | ----- |
| Discovery | [TRS-Filer](https://github.com/elixir-cloud-aai/trs-filer), the tool registry of ELIXIR On-Cloud | Serves the workflow and its IO schema, `ga4gh-io.schema.json` next to the primary descriptor, as the [publishing convention](trs.md#publishing-convention) says |
| Form and run request | [Krini](https://github.com/elixir-cloud-aai/krini), the web portal at <https://portal.elixir-on.cloud>, with [Cloud Components](https://github.com/elixir-cloud-aai/cloud-components) | Builds the input form from the schema, checks the values and builds the WES run request |
| Execution | [Conquest](https://github.com/anuragxxd/conquest), the WES service of the CZ Node at CERIT-SC | Runs the workflow and sends its jobs through proTES, the TES gateway of ELIXIR On-Cloud, to TES services of several Nodes |
| Outputs | Krini, with Cloud Components | Shows the outputs of the run by the schema |

Conquest doesn't read IO schemas: it gets an ordinary WES run request.
The schema is used by the registry, which publishes it, and by the portal,
which builds the request from it and interprets the outputs, as in the
[Portals and clients](portals.md) guide.

## Publishing the schema

The [demo workflow](demo.md#the-demo-files) of this repository is
registered in TRS-Filer as the tool `ga4gh-io-schema-demo`, with its IO
schema as a file of the tool version. The steps to register a workflow
with its schema in TRS-Filer are those of the
[demo with TRS-Filer](demo-trs-filer.md) and the
[end-to-end demo](demo.md#1-register-the-workflow).

## Forms from the schema

Krini loads a workflow from a tool registry by its tool and version IDs
and takes the IO schema from the tool version, as
[Discovery by clients](trs.md#discovery-by-clients) describes; a schema
can also be uploaded or given by URL. It then:

- shows a form for the inputs, by their titles, descriptions, types,
  allowed values and widgets (for example, a slider or radio buttons);
- checks the values as the user types, against the schema and against the
  URI schemes and workflow types that the WES service lists in its service
  info, and shows errors at the input;
- builds the run request from the values: the workflow type, version and
  URL from the schema and the tool registry, and the parameters with the
  names that the engine expects (for WDL, qualified with the workflow's
  name), as [Engine bindings](../specification/engine-bindings.md)
  defines. Users never write the request themselves.

Conquest runs workflows only from GitHub repositories, not from TRS
descriptor URLs. For Conquest, Krini therefore takes the repository, the
commit and the main file from the source URL of the primary descriptor in
TRS-Filer and sends them as Conquest's workflow URL and engine parameters,
so only workflows with a GitHub source at a full commit run there (see
also the [end-to-end demo](demo.md#2-run-it-from-the-command-line)).

## Outputs of runs

Krini records in the tags of a run where its schema came from, finds the
schema again when the run is opened, and shows the outputs of the run:

- by the titles and descriptions of the schema's outputs, in the schema's
  order (see [the normalised outputs object](../specification/outputs.md#the-normalised-outputs-object));
- with the viewer hints of the schema: an output with `html-viewer` is
  previewed in a sandboxed frame, one with `table-viewer` is shown as a
  table with escaped cells, and other files are offered for download (see
  [Rendering schemas and outputs](../security.md#rendering-schemas-and-outputs));
- as partial for a run that ended without completing, with the outputs
  that are missing named (see
  [Runs that don't complete](../specification/outputs.md#runs-that-dont-complete)).

Runs whose schema can't be found again (for example, from an uploaded
schema) show their outputs as the WES service reports them.

## Status

- **Krini:** forms from IO schemas
  ([krini#47](https://github.com/elixir-cloud-aai/krini/issues/47), via
  [krini#155](https://github.com/elixir-cloud-aai/krini/pull/155)) and
  outputs with the schema's hints
  ([krini#132](https://github.com/elixir-cloud-aai/krini/issues/132), via
  [krini#156](https://github.com/elixir-cloud-aai/krini/pull/156)) are on
  Krini's development branch, not in a release; the portal runs a
  development build.
- **Cloud Components:** the elements behind them, for the form
  ([cloud-components#613](https://github.com/elixir-cloud-aai/cloud-components/pull/613)),
  the run request
  ([cloud-components#614](https://github.com/elixir-cloud-aai/cloud-components/pull/614))
  and the outputs
  ([cloud-components#615](https://github.com/elixir-cloud-aai/cloud-components/pull/615)),
  are on the integration branch
  [`feat/io-schema`](https://github.com/elixir-cloud-aai/cloud-components/tree/feat/io-schema),
  not yet on the default branch or in a release
  ([generic-issues#214](https://github.com/elixir-cloud-aai/generic-issues/issues/214)).
- **TRS-Filer:** serves the demo workflow and its IO schema
  ([generic-issues#113](https://github.com/elixir-cloud-aai/generic-issues/issues/113)).

## Documentation

- [Tutorial: Run a Workflow from Its I/O Schema](https://docs.elixir-on.cloud/en/latest/researchers/tutorial-io-schema/):
  the whole flow on the testbed's services, step by step, with the demo
  workflow.
- [Use Krini](https://docs.elixir-on.cloud/en/latest/researchers/krini/):
  the portal, for researchers.
- Krini user guide, sections
  [Workflows from I/O Schemas](https://github.com/elixir-cloud-aai/krini/blob/dev/docs/user-guide/index.md#workflows-from-io-schemas)
  and
  [Outputs of runs from I/O Schemas](https://github.com/elixir-cloud-aai/krini/blob/dev/docs/user-guide/index.md#outputs-of-runs-from-io-schemas):
  the sources of a schema, the run tags and the fallbacks.
