# Contributing to ai-governor

Thanks for wanting to help. Ideas, bug reports and pull requests are all welcome.

## Ground rules

1. **Never touch another person's programs.** The governor acts only on processes owned by the
   account it runs as. Anything that stops a program must keep that check.
2. **Games win, fast.** Getting the model off the GPU when a game starts matters more than a
   graceful shutdown. Don't add waits on that path.
3. **Fail soft.** An unreadable counter or a workload that errors must never crash the service
   or block the decision loop. Log it and carry on.
4. **No secrets in config files.** Keys and webhook URLs come from environment variables.
5. **Quiet by default.** Message people on real state changes only.

## Getting set up

```bash
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```

The decision rules live in `aigovernor/decide.py`, a pure function. If you change what wins, add
a test to `tests/test_decide.py` first. Whole poll cycles are tested with fakes in
`tests/test_service.py`, so most changes can be tested without a game or a GPU.

## Making a change

- For anything bigger than a small fix, open an issue first so we can agree on the approach.
- Keep PRs focused on one thing, and add or update tests.
- Update the README when behaviour or config changes.
- Say in the PR which Windows version and GPU you tested on.

## Reporting a bug

Include your Windows version, GPU, Python version, the output of `aigov check`, and the
relevant lines from `events.jsonl` (in `%LOCALAPPDATA%\ai-governor`). Remove anything you'd
rather not share, such as account names or paths.
