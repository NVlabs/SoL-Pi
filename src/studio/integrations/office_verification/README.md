# Office workflow verification

[Office Action Fusion](../action-fusion/README.md#office-example) · [Runtime setup](../../docs/MANUAL_SETUP.md)

This adapter adds a read-only check to `run_workflow(source="A")`. After the last operation, it independently recalculates the expected values from the original input and checks the delivered files. The agent receives a compact `verification` object and writes the report. For automatic report generation, use the [Action Fusion adapter](../action-fusion/README.md#office-example).

## Read the result

First check whether the call succeeded. Then inspect `verification.status`. Only `PASS` means that all required checks succeeded for this call. On `FAIL`, missing verification or a tool error, preserve the outputs and inspect `failed` and `mismatch`. For ledger differences, check committed entries before retrying a posting operation.

| Workflow | Operation order | Independent checks |
| --- | --- | --- |
| Sales summary (`pg`) | `query → sheet → verify` | Select each invoice's last revision, exclude cancellations, group by item and price, compare CSV rows, formulas and recalculated workbook values, and count cancellations. |
| Invoice posting (`invoice`) | `extract → sheet → post` | Use two PDF text parsers, then compare spreadsheet rows, posting receipts and committed PostgreSQL records. Detect missing, extra or duplicate rows. |
| Quote (`doc`) | `recalc → document → export` | Recompute quantities, prices and discounts. Compare the recalculated workbook, editable Word table and one-page PDF. |
| Channel brief (`slides`) | `recalc → deck → export` | Check the workbook, two slides, channel table, two-page PDF and net amount by channel. |

These templates use integer cents. The [verifier](office_verify.py) expects a text-extractable invoice or a workbook with line numbers and amounts in contiguous columns A through E on the first sheet. Scans and arbitrary forms require separate parsing. Review layout, business terms and the report's wording separately.

## Use the verifier in Python

Use Python 3.12, `openpyxl`, `pypdf`, `python-docx` and `python-pptx`. Put LibreOffice's `soffice` and Poppler's `pdftotext` on `PATH`. With the runtime directory as the working directory, a quote producer can call the verifier directly.

```python
from integrations.office_verification import office_verify

def check_quote(project_root, final_stage):
    full = office_verify.verify("doc", project_root, final=final_stage)
    return office_verify.compact(full), full
```

The project contains <code>inputs/A.xlsx</code> and <code>products/A/</code>. The quote workflow writes <code>products/A/quote.docx</code>, <code>products/A/verified/A.xlsx</code> and <code>products/A/verified/quote.pdf</code>. The real final stage supplies `metrics` in the order units, discount cents, net cents. Send the compact result to the agent. Keep the detailed rows and file digests private.

Invoice verification also needs a no-argument `ledger` callback. The host scopes the table to the current session and reads committed entries in a read-only transaction. Return `ok`, `exists`, `table`, `read_only`, `columns` and `rows`. Each row lists line number, units, unit price, discount and net amount. Missing ledger access prevents a pass.

## Host contract

[The MCP adapter](service.py) needs the Python MCP SDK and an external loopback service. Allocate an isolated workspace and, where applicable, a separate ledger for each session. Keep the inputs and products read-only to the agent. Use only trusted projects and dependencies.

- Run from the project directory. Set `CX_PORT` to the host port and `CX_OPERATIONS` to the comma-separated list of operations in execution order, for example `recalc,document,export`.
- The host receives `[operation, "A"]` via `POST /engine` on `127.0.0.1` and returns a JSON object with `ok` and either `data` or `error`. The host reuses completed steps and prevents duplicate postings.
- Invoice tasks also send `{"vf":"ledger","source":"A"}` for the live query above. Each workflow sends a receipt request with `vf` set to `receipt`. Its `receipt` field contains the full check and `response` contains the text returned to the agent. Track receipt storage independently. A logging failure does not roll back a completed operation.
- For Pi, point `STUDIO_SCHEMA` at [schema.json](schema.json), `STUDIO_SERVER_CMD` at [launch](launch) and `STUDIO_PY` at the virtual environment's Python executable. Load [the workflow extension](../../ext/studio-tools.js).

The host, data, database and model gateway are external dependencies. No host is required for the generated quote tests below.

## Tests

From the runtime directory, activate the virtual environment and run the standalone tests.

```sh
cd "$SOL"
. .venv/bin/activate
python3 -m pip install openpyxl pypdf python-docx python-pptx
python3 integrations/office_verification/test_office_verify.py -v
```

The suite creates a quote and checks missing files, tampering, missing final readings and response contents. Set `VF_QUOTE_FIXTURE` to a complete project containing a real producer's quote to enable the additional fixture test. The invoice workflow requires its own engine and test ledger for end-to-end validation.

## Verification results

We compared four workflows on 19 December 2026 using Pi 1.1.0. The main comparison requested workflow use and ran each task three times per model. The table shows total recorded cost in USD for 12 attempts per configuration. All configurations passed 12 of 12 checks.

| Model | Native | Fused execution | Execution with verification | Change from fused execution |
| --- | ---: | ---: | ---: | ---: |
| GPT-6.1-Sol | 0.37081 | 0.33340 | 0.28125 | −15.6% |
| Claude Opus 5.5 | 0.99162 | 0.91194 | 0.76628 | −16.0% |

The 24 additional free-choice attempts had uneven tool use. Their cost differences cannot be attributed to verification alone. The comparison includes 96 accepted attempts and excludes 18 infrastructure failures. These measurements concern the tested templates and model configurations.
