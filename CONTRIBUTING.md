# Contributing to wirecheck

Thanks for helping. The one rule that matters most: **wirecheck must stay silent on correct code.**
A false error blocks someone's agent and gets the tool uninstalled.

## Setup
```bash
pip install -e ".[dev]"
pytest -q
ruff check src tests bench && ruff format --check src tests bench
```
Python 3.11+, standard library only at runtime.

## Adding or changing a rule
1. Add a positive test (the mistake it must catch) **and** a near-miss test (similar correct code that must stay silent) in `tests/test_checks_<family>.py`.
2. When a fact cannot be known statically (star imports, `__getattr__`, dynamic dispatch, `**kwargs`, external base classes), the rule must stay silent.
3. Every finding's hint must carry the ground truth needed for a one-step fix: the real name, signature, file and line.
4. Run the precision check on real history before opening a PR (see `bench/README.md`).

## Reporting a false positive
Open an issue with the smallest code that reproduces it and the `wirecheck check --format json` output.
