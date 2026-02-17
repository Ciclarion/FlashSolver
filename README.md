# Browser Challenge Agent

Generic browser agent for adversarial web challenges.

The project is designed to be practical in real conditions:
- generic behavior, no hardcoded challenge logic
- local-first execution with low LLM call pressure
- reproducible runs with deterministic action contracts
- usable debug traces when needed

## Quick Start

### 1. Prerequisites

- Python `>=3.10`
- Chromium runtime for Playwright
- One LLM provider:
  - Ollama (local), or
  - OpenAI API key

### 2. Install

```bash
python -m venv .venv
```

Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
pip install -e .
playwright install chromium
```

macOS/Linux:

```bash
source .venv/bin/activate
pip install -e .
playwright install chromium
```

Linux (CI/server image without browser deps):

```bash
playwright install --with-deps chromium
```

### 3. Run

Ollama (local model):

```bash
browser-agent "https://target.example" --provider ollama --model qwen3:14b-q8_0
```

OpenAI:
GPT4.1 mini recommended

Windows PowerShell:

```powershell
$env:OPENAI_API_KEY="sk-..."
browser-agent "https://target.example" --provider openai --model gpt-4.1-mini
```

Debug mode (writes step-level artifacts in `run_debug/`):

```bash
browser-agent "https://target.example" --log-level debug
```

Optional smoke test:

```bash
browser-agent --help
```

## Why This Agent

This repository targets a specific engineering tradeoff: strong autonomy with controlled inference cost.

- Single-agent architecture: one reasoning loop, one decision point per step.
- Low call volume by design: avoids multi-agent orchestration overhead.
- Local model friendly: intended to run effectively with local Ollama models.
- Challenge-agnostic: no selectors, rules, or behaviors hardcoded for one target.

## Operational Profile

Observed run characteristics on the current benchmark set:

- Average runtime: ~290 seconds per run (under 5 minutes).
- Average token usage: ~300,000 tokens per run.

These values are workload-dependent and should be treated as practical reference points rather than hard limits.
Example of a run can be found : `stats.html`

## Strategy: OODA Loop

The runtime follows an OODA cycle:

- Observe: build a structured page snapshot (URL, candidates, hints, context).
- Orient: combine current observation with action history.
- Decide: produce one strict JSON action plan via the LLM.
- Act: execute through Playwright with validation and result capture.

This loop repeats until budget limits, success criteria, or safety stop conditions are reached.

## Architecture

- `runtime.py`: browser lifecycle and page context.
- `observation.py`: extraction of actionable candidates and structured state.
- `strategy.py`: prompt building and LLM decision logic.
- `executor.py`: action execution and sequence handling.
- `engine.py`: main control loop, budgets, stop conditions, chaining.
- `metrics.py`: run metrics and `stats.html` reporting.
- `llm/providers.py`: Ollama/OpenAI provider adapters.

## Logging and Outputs

- `stats.html`: always generated at end of run.
- `run_debug/*`: generated only with `--log-level debug`.
- Console logs: always available.

Debug mode keeps investigation data per step (observation, prompt, response, action result), plus an HTML dump when the anti-stuck guard triggers.

## Safety and Stop Conditions

- Time budget (`--max-run-seconds`)
- Action budget (`--max-actions`)
- Anti-stuck guard:
  - run stops after 10 consecutive LLM decisions without URL change
  - in debug mode, an HTML snapshot is saved before stopping

## Configuration

Environment variables:

- `AGENT_PROVIDER=ollama|openai`
- `AGENT_MODEL=<model_name>`
- `OPENAI_API_KEY=<key>`
- `AGENT_HEADLESS=1`
- `AGENT_MAX_RUN_SECONDS=300`
- `AGENT_LOG_LEVEL=info|debug`
- `OLLAMA_BASE_URL=http://127.0.0.1:11434`
- `OPENAI_BASE_URL=https://api.openai.com/v1`

CLI options:

- `--provider`
- `--model`
- `--headless`
- `--max-run-seconds`
- `--max-actions`
- `--stats`
- `--log-level`

## Dependency Notes

Runtime Python dependencies are intentionally minimal:

- `playwright`
- `python-dotenv`

Provider clients use standard library HTTP (`urllib`), so no extra SDK is required for OpenAI.
