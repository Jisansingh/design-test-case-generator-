# Benchmark results

Raw output produced by `scripts/run_benchmark.py`. Every number in the README
benchmark table must be re-derivable from a file in this directory.

- **Live results:** JS runs `python3 scripts/run_benchmark.py --mode live` with
  his own Groq API key. Files are written directly here as
  `benchmark-live-<UTC timestamp>.json` and `.md`. One run per function
  (n=1); failures are included and no function is cherry-picked. If a function
  is rerun, both runs stay and the writeup must state which run is used and why.
- **Dry-run results:** `--mode dry-run` uses a deterministic fake completion
  function, never calls an LLM, and writes under `dry-run/`. These files are
  tooling proof only and are excluded from headline benchmark numbers.
- **Cost:** not measured. The production completion wrapper does not expose API
  usage/cost data, so reports say `not measured` rather than estimating.
