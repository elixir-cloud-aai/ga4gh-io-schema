// SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
//
// SPDX-License-Identifier: Apache-2.0

// A seeded workflow of the demo (see docs/adoption/testbed.md): reads an
// nf-core-style sample sheet (sample,fastq_1,fastq_2,strandedness, as
// nf-core/rnaseq has it) and writes one line per row, with the sample, its
// strandedness and whether its reads are paired. It reads only the sheet,
// never the FASTQ files, so that it runs anywhere without data. Never run
// by the testbed.
nextflow.enable.dsl = 2

params.input = null

// Checks a row with the rules of the sheet's columns, as the IO schema has
// them (patterns, file schemes, values): the schema is a hint for clients,
// so the workflow checks the rows itself, before it uses a cell
def checkRow(Map row) {
    def strandedness = ['auto', 'forward', 'reverse', 'unstranded']
    def fastq = /^[!-~]+\.f(ast)?q\.gz$/
    def schemes = ['https://', 's3://']
    if (!(row.sample ==~ /^[A-Za-z0-9._-]+$/)) {
        error "A sample name has only letters, digits, dots, underscores and dashes: '${row.sample}'"
    }
    ['fastq_1', 'fastq_2'].each { column ->
        def url = row[column]
        if (!url) {
            if (column == 'fastq_1') {
                error "Sample ${row.sample} has no FASTQ file in fastq_1"
            }
            return
        }
        if (!(url ==~ fastq) || !schemes.any { url.toLowerCase().startsWith(it) } || !hasHost(url)) {
            error "Sample ${row.sample}: ${column} is the https or s3 URL of a FASTQ file, ending in .fastq.gz or .fq.gz"
        }
    }
    if (!(row.strandedness in strandedness)) {
        error "Sample ${row.sample}: the strandedness is one of ${strandedness.join(', ')}"
    }
    return row
}

// Tells whether a value is an absolute URI with a host (for s3, the bucket)
def hasHost(String url) {
    try {
        return new URI(url).host as boolean
    } catch (URISyntaxException ignored) {
        return false
    }
}

process DESCRIBE {
    input:
    val row
    output:
    val line
    exec:
    def reads = row.fastq_2 ? 'paired-end' : 'single-end'
    line = "${row.sample}: ${row.strandedness}, ${reads}"
}

workflow {
    if (!params.input) {
        error 'Give a sample sheet with --input'
    }
    // The sheet as given, without glob patterns; cells as written, untrimmed
    rows = Channel.fromPath(params.input, glob: false)
        .splitCsv(header: true)
        .ifEmpty { error 'The sample sheet has no rows' }
        .map { row -> checkRow(row) }
    DESCRIBE(rows)
        .collectFile(name: 'samples.txt', storeDir: 'results', newLine: true, sort: true)
}
