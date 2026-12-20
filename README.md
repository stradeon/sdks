# Stradeon SDKs

Use the [STX Python SDK](stx/python/) to create isolated sandboxes, run
commands, and move files between your application and the sandbox.

| SDK | Requirements | Example |
| --- | --- | --- |
| [Stradeon Execution Engine · Python](stx/python/) | Python 3.11+ | [Format a JSON file](stx/python/examples/format_json.py) |

## Install from source

From the repository root, in a Python virtual environment, run

```sh
python -m pip install ./stx/python
```

The SDK has no third-party runtime dependencies.

## Run a command

STX access is private. Configure `STX_BASE_URL` with your onboarding endpoint
and supply `STX_API_KEY` through your server's secret manager.

```python
from stradeon_stx import STX

with STX().create_sandbox() as box:
    result = box.run(["python3", "-c", "print(6 * 7)"])
    if result.timeout or result.exit != 0:
        raise RuntimeError(f"Command failed in {box.id}")
    print(result.output)  # 42
```

The context manager closes the sandbox on exit. See the [Python guide](stx/python/README.md)
for file transfers, repository checkouts, and cleanup receipts.

## Run the offline tests

From the repository root, use Python 3.11 or newer. The tests use a simulated
HTTP service and require no installation, network access, or credentials.

```sh
PYTHONPATH=stx/python/src python3 -m unittest discover -s stx/python/tests -v
```

## License

[Apache License 2.0](LICENSE)
