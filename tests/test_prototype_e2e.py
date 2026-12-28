# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

r"""End-to-end test of the prototype, against the running Docker Compose stack.

It follows the path of a user (see ``docs/adoption/prototype.md``): open the
page, pick the demo workflow from the TRS stub, get its form, submit wrong
and then right values, and see the WES run request. It makes the requests
that the page makes, over HTTP. Start the stack first, then set
``PROTOTYPE_URL``::

    make demo
    PROTOTYPE_URL=http://127.0.0.1:8000 \
        pytest -m e2e --no-cov tests/test_prototype_e2e.py

Without ``PROTOTYPE_URL``, the tests are skipped. The browser test also
needs Playwright and its Chromium (``pip install -e .[e2e]``, then
``playwright install chromium``); without Playwright, it is skipped,
unless ``PROTOTYPE_REQUIRE_BROWSER`` is set (as in CI): then it fails.
``PROTOTYPE_BROWSER_CHANNEL`` picks another browser, e.g., ``chrome``.

The tests expect the stack of ``prototype/compose.yaml`` as it is: the TRS
stub serves the demo workflow and the seeded workflows of
``examples/workflows/`` from the checkout, under the name ``trs-stub``, and
no WES is configured. One test edits a schema of the checkout while the
stack runs, as the "play around" section of the testbed page does, and
restores it.
"""

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from ga4gh_io_schema.wes import build_run_request

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        "PROTOTYPE_URL" not in os.environ,
        reason="needs the running prototype (PROTOTYPE_URL)",
    ),
]

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "demo"
WORKFLOWS = ROOT / "examples" / "workflows"
#: The seeded workflows, by directory: their IO schemas.
SEEDED = {
    path.parent: json.loads(path.read_text("utf-8"))
    for path in sorted(WORKFLOWS.glob("*/ga4gh-io.schema.json"))
}
HOST = os.environ.get("PROTOTYPE_URL", "").rstrip("/")
#: The demo workflow, as the page picks it.
PICK = "?tool=ga4gh-io-schema-demo&version=1.1.0&type=WDL"
#: The TRS URL of the demo's primary descriptor, inside the stack (the
#: service name of the stub in prototype/compose.yaml).
WORKFLOW_URL = (
    "http://trs-stub:8080/ga4gh/trs/v2/tools/ga4gh-io-schema-demo/versions/1.1.0"
    "/PLAIN_WDL/descriptor/demo.wdl"
)
#: The values of the demo.
VALUES = json.loads((DEMO / "values.json").read_text("utf-8"))
#: The WES run request for the values of the demo.
RUN_REQUEST = {
    "workflow_params": {
        "io_schema_demo.reads": VALUES["reads"],
        "io_schema_demo.min_mapq": 20,
        "io_schema_demo.read_filter": "proper_pairs",
    },
    "workflow_type": "WDL",
    "workflow_type_version": "1.1",
    "workflow_url": WORKFLOW_URL,
}
#: What the URIs of the mock outputs start with.
MOCK_RUN = "https://mock-run.example.org/outputs/"
#: The schema's message for a wrong mapping quality.
MAPQ_MESSAGE = "The minimum mapping quality is a whole number from 0 to 60"


def call(path: str, values: Any = None) -> tuple[int, Any]:
    """Send a request to the host, as the page does.

    Args:
        path: Path and query on the host.
        values: Values to post as JSON; without them, a GET is sent.

    Returns:
        The status and the parsed JSON body (the text for other bodies).
    """
    data = None if values is None else json.dumps(values).encode("utf-8")
    request = urllib.request.Request(
        f"{HOST}{path}", data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read()
    try:
        return status, json.loads(body)
    except ValueError:
        return status, body.decode("utf-8")


def test_user_gets_the_run_request_of_a_workflow_from_trs() -> None:
    """Test the path from the TRS to the WES run request."""
    status, page = call("/")
    assert status == 200
    assert "<io-schema-form>" in page
    # The page lists the workflows of the TRS stub, and nothing is sent
    status, config = call("/api/config")
    assert config["wes"] is False
    assert config["workflows"][0] == {
        "tool_id": "ga4gh-io-schema-demo",
        "version_id": "1.1.0",
        "descriptor_type": "WDL",
        "name": "I/O Schema demo",
    }
    # The demo and the seeded workflows, no more and no less
    served = {(w["tool_id"], w["descriptor_type"]) for w in config["workflows"]}
    assert served == {("ga4gh-io-schema-demo", "WDL")} | {
        (s["x-ga4gh-workflow"]["trs_tool_id"], s["x-ga4gh-workflow"]["descriptor_type"])
        for s in SEEDED.values()
    }
    # Without a pick, there is no form
    status, _ = call("/api/schema")
    assert status == 404
    # The picked workflow's IO schema comes from the stub
    schema = json.loads((DEMO / "ga4gh-io.schema.json").read_text("utf-8"))
    assert call(f"/api/schema{PICK}") == (200, schema)
    # Wrong values get the schema's own messages
    status, body = call(f"/api/params{PICK}", {**VALUES, "min_mapq": 61})
    assert status == 400
    assert body["errors"][0] == {"pointer": "/min_mapq", "message": MAPQ_MESSAGE}
    # Right values give the WES run request
    status, body = call(f"/api/params{PICK}", VALUES)
    assert status == 200
    assert body["run_request"] == RUN_REQUEST
    # Without a WES, the request isn't sent
    status, body = call(f"/api/runs{PICK}", VALUES)
    assert status == 404


def _sync_api() -> Any:
    """Import Playwright's sync API, or skip the test without it.

    Returns:
        The module ``playwright.sync_api``.
    """
    if os.environ.get("PROTOTYPE_REQUIRE_BROWSER"):
        import playwright.sync_api as sync_api

        return sync_api
    return pytest.importorskip("playwright.sync_api")


def test_user_gets_the_run_request_in_the_browser() -> None:
    """Test the same path in a browser: the page, the picker and the form."""
    sync_api = _sync_api()
    channel = os.environ.get("PROTOTYPE_BROWSER_CHANNEL")
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel)
        try:
            page = browser.new_page()
            page.goto(f"{HOST}/")
            # The picker lists the workflow of the stub; no form before a pick
            page.wait_for_selector("#workflow option:nth-child(2)", state="attached")
            page.select_option("#workflow", label="I/O Schema demo 1.1.0 (WDL)")
            page.wait_for_selector("#title:has-text('I/O Schema demo')")
            form = page.locator("io-schema-form")
            form.get_by_label("Aligned reads (BAM)").fill(VALUES["reads"])
            mapq = form.get_by_label("Minimum mapping quality")
            mapq.fill("61")
            form.get_by_role("button", name="Submit").click()
            page.wait_for_selector(f"io-schema-form :text('{MAPQ_MESSAGE}')")
            mapq.fill("20")
            form.get_by_role("radio", name="proper_pairs").check()
            form.get_by_role("button", name="Submit").click()
            page.wait_for_selector("#request:has-text('workflow_url')")
            request = json.loads(page.locator("#request").text_content() or "")
        finally:
            browser.close()
    assert request == RUN_REQUEST


def test_user_switches_between_inputs_and_outputs() -> None:
    """Test the tabs: mouse, keys, the URL fragment and a picked workflow."""
    sync_api = _sync_api()
    channel = os.environ.get("PROTOTYPE_BROWSER_CHANNEL")
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel)
        try:
            page = browser.new_page(viewport={"width": 360, "height": 640})
            page.goto(f"{HOST}/{PICK}")
            page.wait_for_selector("#title:has-text('I/O Schema demo')")
            inputs = page.get_by_role("tab", name="Inputs")
            outputs = page.get_by_role("tab", name="Outputs")
            # The Inputs tab is open, as the page was before the tabs, and
            # fits a narrow screen without scrolling sideways
            assert inputs.get_attribute("aria-selected") == "true"
            assert page.locator("#panel-inputs").is_visible()
            assert page.locator("#panel-outputs").is_hidden()
            assert page.evaluate("document.documentElement.scrollWidth") <= 360
            # With a form, the panel itself is no stop of the tab order
            assert page.locator("#panel-inputs").get_attribute("tabindex") is None
            # The banner shows on both tabs
            assert page.locator(".poc").is_visible()
            # The open tab has a bar of its own, not only another colour
            bar = "e => getComputedStyle(e).borderBottomColor"
            assert inputs.evaluate(bar) != outputs.evaluate(bar)
            # Mouse: the fragment keeps the tab, the query the workflow
            outputs.click()
            assert outputs.get_attribute("aria-selected") == "true"
            assert page.locator("#panel-inputs").is_hidden()
            assert page.get_by_text("mock data").is_visible()
            assert page.locator(".poc").is_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= 360
            assert page.url == f"{HOST}/{PICK}#outputs"
            # A reload keeps the open tab and the workflow
            page.reload()
            page.wait_for_selector(
                "#title:has-text('I/O Schema demo')", state="attached"
            )
            assert outputs.get_attribute("aria-selected") == "true"
            assert page.locator("#panel-outputs").is_visible()
            # Keys: the arrows move and open, only the open tab is focusable
            outputs.focus()
            page.keyboard.press("ArrowRight")
            assert inputs.get_attribute("aria-selected") == "true"
            assert page.locator("#panel-inputs").is_visible()
            assert page.locator("#panel-outputs").is_hidden()
            assert page.evaluate("document.activeElement.dataset.tab") == "inputs"
            assert outputs.get_attribute("tabindex") == "-1"
            assert page.url == f"{HOST}/{PICK}"
            page.keyboard.press("End")
            assert outputs.get_attribute("aria-selected") == "true"
            assert page.locator("#panel-outputs").is_visible()
            assert page.locator("#panel-inputs").is_hidden()
            page.keyboard.press("Home")
            assert inputs.get_attribute("aria-selected") == "true"
            # With a modifier, the keys are the browser's
            page.keyboard.press("Shift+ArrowRight")
            assert inputs.get_attribute("aria-selected") == "true"
            # A link to the other tab (the fragment changes, no reload)
            page.evaluate("location.hash = '#outputs'")
            page.wait_for_selector("#panel-outputs:not([hidden])")
            # Back to the URL before the link: the Inputs tab
            page.go_back()
            page.wait_for_selector("#panel-inputs:not([hidden])")
            assert outputs.get_attribute("aria-selected") == "false"
            page.go_forward()
            page.wait_for_selector("#panel-outputs:not([hidden])")
            # Picking another workflow keeps the open tab
            page.select_option("#workflow", label="Greetings 1.0.0 (NFL)")
            page.wait_for_url(lambda url: "#outputs" in url and PICK not in url)
            page.wait_for_selector("#title:has-text('Greetings')", state="attached")
            assert outputs.get_attribute("aria-selected") == "true"
        finally:
            browser.close()


#: The background of the page, light and dark (``--bg`` of ``form.css``).
LIGHT, DARK = "rgb(248, 250, 252)", "rgb(11, 15, 24)"
#: Makes ``localStorage`` throw, as in a browser that blocks storage.
BLOCK_STORAGE = """Object.defineProperty(window, "localStorage", {
  get() { throw new DOMException("blocked", "SecurityError"); },
});"""


@pytest.mark.parametrize(
    ("system", "own", "other", "own_name", "other_name"),
    [
        ("light", LIGHT, DARK, "Light", "Dark"),
        ("dark", DARK, LIGHT, "Dark", "Light"),
    ],
)
def test_user_switches_the_colour_scheme(
    system: str, own: str, other: str, own_name: str, other_name: str
) -> None:
    """Test the buttons: mouse, keys, a reload, another page and the system."""
    sync_api = _sync_api()
    channel = os.environ.get("PROTOTYPE_BROWSER_CHANNEL")
    background = "getComputedStyle(document.body).backgroundColor"
    native = "getComputedStyle(document.documentElement).colorScheme"
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel)
        try:
            page = browser.new_page(
                viewport={"width": 360, "height": 640}, color_scheme=system
            )
            page.goto(f"{HOST}/{PICK}")
            page.wait_for_selector("#title:has-text('I/O Schema demo')")
            group = page.get_by_role("group", name="Colour scheme")

            def button(name: str) -> Any:
                return group.get_by_role("button", name=name, exact=True)

            def pressed() -> list[str]:
                return list(group.locator("[aria-pressed=true]").all_text_contents())

            # The system's scheme by default; the header fits a narrow screen
            assert pressed() == ["System"]
            assert page.evaluate(background) == own
            assert page.evaluate("document.documentElement.scrollWidth") <= 360
            # Mouse: the other scheme, also for native controls
            button(other_name).click()
            assert pressed() == [other_name]
            assert page.evaluate(background) == other
            assert page.evaluate(native) == other_name.lower()
            # On paper, a picked scheme is always light
            page.emulate_media(media="print")
            assert page.evaluate(background) == LIGHT
            page.emulate_media(media="screen")
            # Picking a workflow loads the page again, in the picked scheme
            page.select_option("#workflow", label="Greetings 1.0.0 (NFL)")
            page.wait_for_selector("#title:has-text('Greetings')")
            assert pressed() == [other_name]
            assert page.evaluate(background) == other
            # Before the page's modules run: a plain load without them
            page.route("**/app.js", lambda route: route.abort())
            page.reload()
            assert page.evaluate(background) == other
            assert pressed() == [other_name]
            # A pick stays when the system changes
            page.emulate_media(color_scheme="light" if system == "dark" else "dark")
            button(own_name).click()
            assert page.evaluate(background) == own
            # Keys: back to the system, which the page then follows
            button("System").focus()
            page.keyboard.press("Enter")
            assert pressed() == ["System"]
            assert page.evaluate(background) == other
            page.emulate_media(color_scheme=system)
            assert page.evaluate(background) == own
            page.keyboard.press("Tab")
            page.keyboard.press("Tab")
            page.keyboard.press("Space")
            assert pressed() == ["Dark"]
            button("System").click()
            page.reload()
            assert pressed() == ["System"]
            assert page.evaluate(background) == own
        finally:
            browser.close()


def test_colour_scheme_works_where_storage_is_blocked() -> None:
    """Test that the page works without storage, and a pick lasts for the page."""
    sync_api = _sync_api()
    channel = os.environ.get("PROTOTYPE_BROWSER_CHANNEL")
    background = "getComputedStyle(document.body).backgroundColor"
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel)
        try:
            page = browser.new_page(color_scheme="light")
            errors: list[Any] = []
            page.on("pageerror", lambda error: errors.append(error))
            page.add_init_script(BLOCK_STORAGE)
            page.goto(f"{HOST}/{PICK}")
            page.wait_for_selector("#title:has-text('I/O Schema demo')")
            page.get_by_role("button", name="Dark", exact=True).click()
            assert page.evaluate(background) == DARK
            page.reload()
            page.wait_for_selector("#title:has-text('I/O Schema demo')")
            assert page.evaluate(background) == LIGHT
            assert errors == []
        finally:
            browser.close()


def pick(schema: dict[str, Any]) -> str:
    """Build the query that picks the workflow of a schema.

    Args:
        schema: The IO schema.

    Returns:
        The query, with ``tool``, ``version`` and ``type``.
    """
    block = schema["x-ga4gh-workflow"]
    return (
        f"?tool={block['trs_tool_id']}&version={block['trs_version_id']}"
        f"&type={block['descriptor_type']}"
    )


def test_seeded_workflows_give_run_requests() -> None:
    """Test that each seeded workflow is listed and gives its run request."""
    _, config = call("/api/config")
    listed = {(w["tool_id"], w["descriptor_type"]) for w in config["workflows"]}
    for directory, schema in SEEDED.items():
        block = schema["x-ga4gh-workflow"]
        assert (block["trs_tool_id"], block["descriptor_type"]) in listed
        assert call(f"/api/schema{pick(schema)}") == (200, schema)
        values = json.loads((directory / "values.json").read_text("utf-8"))
        status, body = call(f"/api/params{pick(schema)}", values)
        assert status == 200
        request = body["run_request"]
        assert request["workflow_type"] == block["descriptor_type"]
        assert request["workflow_url"].startswith(
            "http://trs-stub:8080/ga4gh/trs/v2/tools/"
        )
        # As the package builds them from the checkout's files
        expected = build_run_request(schema, values, workflow_url="x")
        assert request["workflow_params"] == expected["workflow_params"]


def test_mock_outputs_come_from_the_checkout() -> None:
    """Test that the host serves the mock outputs, read on each request.

    The test edits a file of the checkout and restores it, as
    :func:`test_edited_schema_shows_without_a_restart` does.
    """
    directory = WORKFLOWS / "report-snakemake"
    schema = SEEDED[directory]
    status, body = call(f"/api/outputs{pick(schema)}")
    assert status == 200
    assert body["outputs"] == schema["properties"]["outputs"]
    files = body["mock_outputs"]
    assert files.keys() == {"report", "summary", "plot", "log"}
    # Same origin as the page
    assert all(url.startswith(f"{HOST}/") for url in files.values())
    path = directory / "mock-outputs" / "results" / "summary.csv"
    original = path.read_bytes()
    summary = files["summary"].removeprefix(HOST)
    assert call(summary) == (200, original.decode("utf-8"))
    try:
        path.write_text("word,count\nedited,1\n", "utf-8")
        assert call(summary) == (200, "word,count\nedited,1\n")
    finally:
        path.write_bytes(original)


#: The seeded workflow with mock outputs.
REPORT = WORKFLOWS / "report-snakemake"
#: A script in markup, which renames the page if it runs.
ATTACK = "<img src=x onerror=\"top.document.title='pwned'\">"
#: A report that tries to run scripts, to leave its frame and to load files.
HOSTILE_REPORT = f"""<!doctype html>
<meta http-equiv="refresh" content="0; url=https://evil.example/refresh">
<link rel="stylesheet" href="https://evil.example/style.css">
<style>h1 {{ color: rgb(1, 2, 3); background: url(https://evil.example/bg) }}</style>
<h1>Hostile</h1>
<script>top.document.title = "pwned"; top.location = "https://evil.example/"</script>
{ATTACK}
<img src="https://evil.example/pixel">
<iframe src="https://evil.example/frame"></iframe>
<a id="top" target="_top" href="https://evil.example/top">Out of the frame</a>
<form action="https://evil.example/form"><button>Send</button></form>
"""


def test_outputs_show_by_their_hints_in_the_browser() -> None:
    """Test the Outputs tab: a report, a table, a plot and a download."""
    sync_api = _sync_api()
    channel = os.environ.get("PROTOTYPE_BROWSER_CHANNEL")
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel)
        try:
            page = browser.new_page(viewport={"width": 360, "height": 640})
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"{HOST}/{pick(SEEDED[REPORT])}#outputs")
            outputs = page.locator("#outputs")
            table = outputs.get_by_role("table", name="Word counts (CSV)")
            table.wait_for()
            assert outputs.locator("h2").all_text_contents() == [
                "Report (HTML)",
                "Word counts (CSV)",
                "Plot (PNG)",
                "Log (text)",
            ]
            # Cells are text, markup included
            assert table.get_by_role("columnheader").all_text_contents() == [
                "word",
                "count",
            ]
            assert table.get_by_text("<b>markup</b>", exact=True).is_visible()
            assert table.locator("b, script").count() == 0
            # The report has its styles and its plot, but no scripts
            assert outputs.locator("iframe").get_attribute("sandbox") == ""
            report = page.frame_locator("#outputs iframe")
            assert report.get_by_text("No script ran in this report.").is_visible()
            loaded = "e => e.decode().then(() => e.naturalWidth)"
            assert report.locator("img").evaluate(loaded) == 320
            border = "e => getComputedStyle(e).borderTopWidth"
            assert report.locator("body").evaluate(border) == "8px"
            # The plot is an image of the host
            plot = outputs.get_by_role("img", name="Plot (PNG)")
            assert plot.evaluate(loaded) == 320
            # Each file is offered for download, the log only so
            links = outputs.get_by_role("link")
            assert links.all_text_contents() == [
                "Download report.html",
                "Download summary.csv",
                "Download plot.png",
                "Download log.txt",
            ]
            with page.expect_download() as download:
                links.last.click()
            assert download.value.suggested_filename == "log.txt"
            # The keys reach the table and scroll it; no stop on the panel
            assert page.locator("#panel-outputs").get_attribute("tabindex") is None
            region = outputs.get_by_role("region", name="Word counts (CSV)")
            region.focus()
            page.keyboard.press("End")
            page.wait_for_timeout(500)
            assert region.evaluate("e => e.scrollTop") > 0
            assert page.evaluate("document.documentElement.scrollWidth") <= 360
            # A workflow without mock outputs says so
            page.goto(f"{HOST}/{PICK}#outputs")
            outputs.get_by_text("This workflow has no mock outputs.").wait_for()
            page.goto(f"{HOST}/#outputs")
            outputs.get_by_text("no workflow is picked").wait_for()
            assert errors == []
        finally:
            browser.close()


def test_hostile_outputs_stay_inert_in_the_browser() -> None:
    """Test a hostile table, report, image, file name and URLs.

    The test edits files of the checkout and restores them, as
    :func:`test_edited_schema_shows_without_a_restart` does.
    """
    sync_api = _sync_api()
    channel = os.environ.get("PROTOTYPE_BROWSER_CHANNEL")
    results = REPORT / "mock-outputs" / "results"
    listed = REPORT / "mock-outputs.json"
    # A name with markup, which seems to end in `.png` where U+202E works
    named = results / "<img src=x onerror=alert(1)>\u202egnp.svg"
    originals = {p: p.read_bytes() for p in (listed, *results.iterdir())}
    failed: dict[str, str | None] = {}
    finished: list[str] = []
    dialogs: list[str] = []

    def dismiss(dialog: Any) -> None:
        dialogs.append(dialog.message)
        dialog.dismiss()

    outputs_object = {
        "report": f"{MOCK_RUN}results/report.html",
        "summary": f"{MOCK_RUN}results/summary.csv",
        "plot": f"{MOCK_RUN}results/{urllib.parse.quote(named.name)}",
        "log": "javascript:top.document.title='pwned'",
    }
    try:
        listed.write_text(json.dumps(outputs_object), "utf-8")
        (results / "report.html").write_text(HOSTILE_REPORT, "utf-8")
        cell = ATTACK.replace('"', '""')
        (results / "summary.csv").write_text(f'"{cell}",b\n"{cell}",1\n', "utf-8")
        named.write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", "utf-8")
        with sync_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=channel)
            try:
                page = browser.new_page()
                page.on("requestfailed", lambda r: failed.update({r.url: r.failure}))
                page.on("requestfinished", lambda r: finished.append(r.url))
                page.on("dialog", dismiss)
                page.goto(f"{HOST}/{pick(SEEDED[REPORT])}#outputs")
                outputs = page.locator("#outputs")
                report = page.frame_locator("#outputs iframe")
                heading = report.get_by_role("heading", name="Hostile")
                heading.wait_for()
                # Its own styles apply
                colour = "e => getComputedStyle(e).color"
                assert heading.evaluate(colour) == "rgb(1, 2, 3)"
                # Neither a link out of the frame nor a form works
                report.locator("#top").click()
                report.get_by_role("button", name="Send").click()
                # Markup in the header and the cells is text
                assert outputs.locator("th").first.text_content() == ATTACK
                assert outputs.locator("td").first.text_content() == ATTACK
                # An SVG file isn't shown; its name is text and shows its end
                note = "A file of type application/octet-stream can't be shown here."
                assert outputs.get_by_text(note).is_visible()
                name = "Download <img src=x onerror=alert(1)>\ufffdgnp.svg"
                assert outputs.get_by_role("link", name=name, exact=True).is_visible()
                assert outputs.locator("img").count() == 0
                # The URL off the allow-list is text, not a link
                assert outputs.get_by_text(outputs_object["log"]).is_visible()
                assert outputs.get_by_role("link").count() == 3
                page.wait_for_timeout(500)
                assert page.title() != "pwned"
                assert page.url.startswith(f"{HOST}/")
            finally:
                browser.close()
    finally:
        named.unlink(missing_ok=True)
        for path, content in originals.items():
            path.write_bytes(content)
    assert dialogs == []
    # Nothing was loaded from elsewhere: the policy of the report stopped each
    # attempt, not the lack of a network
    assert [url for url in finished if not url.startswith(f"{HOST}/")] == []
    evil = {url: why for url, why in failed.items() if "evil.example" in url}
    assert evil.keys() >= {f"https://evil.example/{n}" for n in ("style.css", "pixel")}
    assert set(evil.values()) == {"csp"}


#: The seeded workflow with a sample sheet.
SHEET = SEEDED[WORKFLOWS / "samplesheet-nextflow"]
#: The message of the sheet's schema for a wrong sample name.
SAMPLE_MESSAGE = "A sample name has only letters, digits, dots, underscores and dashes"


def test_rows_become_an_attached_sheet() -> None:
    """Test over the API that rows give a path and the file's content."""
    rows = [{"sample": "S1", "fastq_1": "https://x.example/1.fq.gz"}]
    status, body = call(f"/api/params{pick(SHEET)}", {"input": rows})
    assert status == 400
    assert body["errors"] == [
        {"pointer": "/input/0/strandedness", "message": "A value is required."}
    ]
    rows[0]["strandedness"] = "auto"
    status, body = call(f"/api/params{pick(SHEET)}", {"input": rows})
    assert status == 200
    assert body["run_request"]["workflow_params"] == {"input": "samplesheet.csv"}
    assert body["attachments"] == [
        {
            "name": "samplesheet.csv",
            "media_type": "text/csv; charset=utf-8; header=present",
            "content": "sample,fastq_1,fastq_2,strandedness\r\n"
            "S1,https://x.example/1.fq.gz,,auto\r\n",
        }
    ]


def test_user_fills_in_a_sample_sheet_in_the_browser() -> None:
    """Test the grid: rows, messages in cells, and the attached file."""
    sync_api = _sync_api()
    channel = os.environ.get("PROTOTYPE_BROWSER_CHANNEL")
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel)
        try:
            page = browser.new_page(viewport={"width": 360, "height": 640})
            page.goto(f"{HOST}/{pick(SHEET)}")
            form = page.locator("io-schema-form")
            submit = form.get_by_role("button", name="Submit")
            table = form.get_by_role("table", name="Sample sheet")
            url = form.get_by_role("textbox", name="Sample sheet *", exact=True)

            def cell(row: int, column: str) -> Any:
                role = "combobox" if column.startswith("Strand") else "textbox"
                return table.get_by_role(role, name=f"{column} Row {row}", exact=True)

            # A URL by default, as for any file
            form.get_by_role("radio", name="Fill in a table").wait_for()
            assert table.is_hidden()
            form.get_by_role("radio", name="Fill in a table").check()
            assert table.is_visible()
            assert form.get_by_placeholder("URL or path").is_hidden()
            # The table scrolls on its own on a narrow screen
            assert page.evaluate("document.documentElement.scrollWidth") <= 360
            # The columns in the order of the schema, titles and help as text
            headers = table.locator("thead th span").all_text_contents()
            assert headers == ["Sample *", "Reads 1 *", "Reads 2", "Strandedness *"]
            assert table.get_by_text("Leave it empty for single-end").is_visible()
            # Wrong cells show their messages; markup in a cell stays text
            attack = "<img src=x onerror=document.title='pwned'>"
            cell(1, "Sample *").fill(attack)
            cell(1, "Strandedness *").select_option("reverse")
            form.get_by_role("button", name="Add row").click()
            cell(2, "Sample *").fill("S2")
            submit.click()
            message = table.locator("tbody tr").nth(0).get_by_text(SAMPLE_MESSAGE)
            message.wait_for()
            assert cell(1, "Sample *").get_attribute("aria-invalid") == "true"
            assert cell(2, "Sample *").get_attribute("aria-invalid") is None
            # The first wrong cell is in sight
            focused = "document.activeElement.getAttribute('aria-labelledby')"
            named = cell(1, "Sample *").get_attribute("aria-labelledby")
            assert page.evaluate(focused) == named
            assert cell(2, "Reads 1 *").get_attribute("aria-invalid") == "true"
            assert table.get_by_text("A value is required.").count() == 3
            assert "values have errors" in (page.locator("#request").inner_text())
            # Rows can be removed: the second one is the first now
            form.get_by_role("button", name="Remove row 1").click()
            assert table.locator("tbody tr").count() == 1
            assert cell(1, "Sample *").input_value() == "S2"
            # A quote and a comma are quoted in the file; markup stays text
            reads = f'https://x.example/{attack.replace(" ", "%20")},"1".fq.gz'
            cell(1, "Reads 1 *").fill(reads)
            cell(1, "Strandedness *").select_option("auto")
            submit.click()
            page.wait_for_selector("#attachments pre")
            request = json.loads(page.locator("#request").text_content() or "")
            name = page.locator("#attachments h3").text_content()
            content = page.locator("#attachments pre").text_content()
            assert page.locator("#attachments img, #request img").count() == 0
            assert page.title() != "pwned"
            assert table.locator("[aria-invalid]").count() == 0
            # No row at all: the message of the sheet
            form.get_by_role("button", name="Remove row 1").click()
            submit.click()
            form.get_by_text("Give at least one row").wait_for()
            assert page.locator("#attachments pre").count() == 0
            # Back to a URL, which needs no attachment
            form.get_by_role("radio", name="Enter a URL").check()
            url.fill("https://x.example/sheet.csv")
            submit.click()
            page.wait_for_selector("#request:has-text('x.example/sheet.csv')")
            assert page.locator("#attachments pre").count() == 0
        finally:
            browser.close()
    assert request["workflow_params"] == {"input": "samplesheet.csv"}
    assert name == "Attachment: samplesheet.csv"
    quoted = reads.replace('"', '""')
    assert content == (
        f'sample,fastq_1,fastq_2,strandedness\r\nS2,"{quoted}",,auto\r\n'
    )


def test_cells_of_other_types_and_errors_of_rows_in_the_browser() -> None:
    """Test cells that the seeded sheet lacks, and errors without a cell.

    The test edits the schema of the sheet in the checkout and restores it,
    as :func:`test_edited_schema_shows_without_a_restart` does.
    """
    sync_api = _sync_api()
    channel = os.environ.get("PROTOTYPE_BROWSER_CHANNEL")
    path = WORKFLOWS / "samplesheet-nextflow" / "ga4gh-io.schema.json"
    original = path.read_bytes()
    schema = json.loads(original)
    hint = schema["properties"]["inputs"]["properties"]["input"][
        "x-ga4gh-tabular-schema"
    ]
    hint["items"] = {
        "type": "object",
        "properties": {
            "n": {"type": "integer", "title": "Number"},
            "on": {"type": "boolean", "title": "On", "default": True},
            "flag": {"type": "boolean", "title": "Flag"},
            "day": {"type": "string", "format": "date", "title": "Day"},
        },
        "required": ["n"],
        "x-ga4gh-error-message": "Give a number",
    }
    try:
        path.write_text(json.dumps(schema), "utf-8")
        with sync_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=channel)
            try:
                page = browser.new_page()
                page.goto(f"{HOST}/{pick(schema)}")
                form = page.locator("io-schema-form")
                submit = form.get_by_role("button", name="Submit")
                form.get_by_role("radio", name="Fill in a table").check()
                # The message of the rows has no cell: it names the row
                submit.click()
                form.get_by_text("Row 1: Give a number", exact=True).wait_for()
                form.get_by_role("textbox", name="Number * Row 1").fill("7")
                on = form.get_by_role("combobox", name="On Row 1")
                assert on.input_value() == "true"
                on.select_option("false")
                form.get_by_role("combobox", name="Flag Row 1").select_option("true")
                form.locator("tbody input[type=date]").first.fill("2026-12-26")
                add = form.get_by_role("button", name="Add row")
                add.click()
                form.get_by_role("textbox", name="Number * Row 2").fill("8")
                # A default can be emptied
                form.get_by_role("combobox", name="On Row 2").select_option("")
                submit.click()
                page.wait_for_selector("#attachments pre")
                content = page.locator("#attachments pre").text_content()
                # The focus moves to the next row's button, then to "Add row"
                form.get_by_role("button", name="Remove row 1").click()
                focused = "document.activeElement.getAttribute('aria-label')"
                assert page.evaluate(focused) == "Remove row 1"
                form.get_by_role("button", name="Remove row 1").click()
                assert page.evaluate("document.activeElement.textContent") == "Add row"
                # Values that the host wouldn't read are refused with a message
                add.click()
                number = form.get_by_role("textbox", name="Number * Row 1")
                number.evaluate("(e) => { e.value = 'x'.repeat(2 ** 20); }")
                submit.click()
                form.get_by_text("too large to send").wait_for()
            finally:
                browser.close()
    finally:
        path.write_bytes(original)
    assert content == "n,on,flag,day\r\n7,false,true,2026-12-26\r\n8,,,\r\n"


def test_late_answers_dont_replace_newer_ones_in_the_browser() -> None:
    """Test overlapping submissions, and a run of an earlier request.

    The browser holds the answers back; the WES is one that it makes up.
    """
    sync_api = _sync_api()
    channel = os.environ.get("PROTOTYPE_BROWSER_CHANNEL")
    held: list[Any] = []

    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel)
        try:
            page = browser.new_page()

            def hold(action: Any) -> Any:
                """Do what sends a request, and return the request held back."""
                count = len(held)
                action()
                for _ in range(100):
                    if len(held) > count:
                        return held[-1]
                    page.wait_for_timeout(50)
                raise AssertionError("no request was sent")

            page.route("**/api/params*", lambda route: held.append(route))
            page.route("**/api/runs*", lambda route: held.append(route))
            config = {**call("/api/config")[1], "wes": True}
            page.route("**/api/config", lambda route: route.fulfill(json=config))
            page.goto(f"{HOST}/{pick(SHEET)}")
            form = page.locator("io-schema-form")
            url = form.get_by_role("textbox", name="Sample sheet *", exact=True)
            submit = form.get_by_role("button", name="Submit")
            send = page.locator("#submit-run")
            shown = page.locator("#request")
            url.fill("https://x.example/old.csv")
            old = hold(submit.click)
            url.fill("https://x.example/new.csv")
            new = hold(submit.click)
            new.continue_()
            page.wait_for_selector("#request:has-text('new.csv')")
            with page.expect_response("**/api/params*"):
                old.continue_()
            page.wait_for_timeout(300)
            assert "new.csv" in shown.inner_text()
            # The run is one of the shown request; a newer request keeps the
            # answer, as the run exists, but doesn't claim it
            run = hold(send.click)
            assert "new.csv" in (run.request.post_data or "")
            url.fill("https://x.example/newest.csv")
            newest = hold(submit.click)
            assert send.is_hidden()
            run.fulfill(json={"run_id": "run-1", "state": "QUEUED"})
            page.get_by_text("For an earlier request: Run run-1: QUEUED").wait_for()
            newest.continue_()
            page.wait_for_selector("#request:has-text('newest.csv')")
            assert "run-1" in page.locator("#run").inner_text()
            assert send.is_enabled()
        finally:
            browser.close()


def test_edited_schema_shows_without_a_restart() -> None:
    """Test the "play around" path: an edit of the checkout is served at once.

    The test edits a file of the checkout and restores it (the suite
    doesn't run tests in parallel); if it is killed halfway, ``git
    checkout -- examples/workflows`` restores the file.
    """
    path = WORKFLOWS / "word-count-cwl" / "ga4gh-io.schema.json"
    original = path.read_bytes()
    schema = json.loads(original)
    edited = {**schema, "title": "Count words (edited)"}
    try:
        path.write_text(json.dumps(edited), "utf-8")
        assert call(f"/api/schema{pick(schema)}") == (200, edited)
    finally:
        path.write_bytes(original)
    assert call(f"/api/schema{pick(schema)}") == (200, schema)
