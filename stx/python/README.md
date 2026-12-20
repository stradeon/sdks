# STX for Python

Create sandboxes, run commands, and transfer files with the Stradeon
Execution Engine. The client is synchronous and uses the Python 3.11+
standard library.

## Install

From the root of a [Stradeon SDKs checkout](https://github.com/stradeon/sdks),
install the package into a virtual environment.

```sh
python -m pip install ./stx/python
```

## Connect

STX access is private. Have your server's secret manager supply `STX_API_KEY`
and configure `STX_BASE_URL` with the endpoint provided during onboarding.
Use the service URL **without** the trailing `/v1`. The SDK adds the version
and sends your key as a bearer credential. Keep the key out of source code,
logs, and browser applications.

`STX()` reads those two environment variables. You can also pass
`STX(api_key=key, base_url=url)` explicitly. Use HTTPS for remote endpoints.
For a local service the client also supports a Unix socket URL such as
`unix:///path/to/service.sock` or a loopback HTTP URL.

## Run a command

```python
from stradeon_stx import STX

client = STX()
with client.create_sandbox() as box:
    print("Sandbox", box.id)
    result = box.run(["python3", "-c", "print(sum(range(10)))"], seconds=10)
    if result.timeout or result.exit != 0:
        raise RuntimeError(f"Command failed in {box.id}")
    print(result.output)  # 45

print("Cleanup receipt", box.receipt)
```

Pass the executable and each argument separately. STX runs the argument
list directly. `output` combines standard output and standard error.
`truncated` indicates partial output. A nonzero exit or command timeout
returns a `CommandResult`, so check both `exit` and `timeout`.

## Work with files

```python
with client.create_sandbox() as box:
    box.write_file("input.txt", "Hello, STX!".encode("utf-8"))
    data = box.read_file("input.txt")
    print(data.decode("utf-8"))
```

Paths are relative to the sandbox workspace. The SDK transfers bytes in
chunks of up to 48 KiB, checks the number of bytes written, and follows
the service's continuation header on reads. The default write replaces
the file. Writing `b""` creates or truncates it. For an append, pass
`offset=` with the exact current length in bytes. Reads also accept a
starting byte offset. Each chunk consumes a file operation.

## Start from a repository archive

Authorize access to the source in your application. Supply the numeric
repository ID, the full commit and root tree IDs (40 lowercase hexadecimal
characters each), and a gzip-compressed tar archive with one top-level
directory. STX checks the extracted tree against the supplied ID.

```python
with open("source.tar.gz", "rb") as archive:
    box = client.create_sandbox(
        archive=archive,
        repository_id=repository_id,
        revision=commit_sha,
        tree=tree_sha,
    )

with box:
    print(box.id, box.info["status"])
```

A binary file is streamed from its current position. You can also supply
the compressed bytes directly. The current compressed size limit is 128 MiB.

## Inspect and close sandboxes

| Call | Result |
| --- | --- |
| `client.list_images()` | Image profiles and resources. Use an image ID with `create_sandbox(image=...)`. |
| `client.list_sandboxes()` | Handles for active sandboxes visible to the credential. |
| `client.get_sandbox(sandbox_id)` | A handle with a fresh snapshot of status and usage in `box.info`. |
| `box.close()` | The verified cleanup receipt, also available as `box.receipt`. |

A `with` block closes the sandbox on exit, including when your code raises.
Using `with` on an existing sandbox closes that sandbox too. To inspect
without closing, read `client.get_sandbox(sandbox_id).info` directly.

Run one operation at a time per sandbox. The current service allows 63 file
or command operations per sandbox, 120 seconds idle, and 900 seconds total.
The command deadline defaults to 30 seconds and accepts 1–300 seconds.
The separate `STX(timeout=330)` setting controls the socket timeout in seconds.

## Handle failures

`STXError` exposes `code` and `status` (an HTTP status when available).
A busy sandbox returns `sandbox_busy` with status 409. A connection failure
raises `transport_error`. The client never automatically retries a request
or follows a redirect.

If a close returns HTTP 202, STX requested cancellation and cleanup remains
unconfirmed. The SDK raises `STXError` with code `cleanup_unconfirmed`.
It also rejects a receipt for another run. If your code already raised,
the context manager preserves that exception and adds a cleanup note.
Keep the sandbox ID and reconcile uncertain work before repeating it.

## Verify a checkout

Run the offline tests from the repository root on Python 3.11 or newer.
They use synthetic responses and need neither a key nor a live endpoint.

```sh
PYTHONPATH=stx/python/src python3 -m unittest discover -s stx/python/tests -v
```

For a live check, install the package and configure an authorized test
endpoint and key first. This example creates a sandbox and executes a
command, which can consume service usage.

```sh
python stx/python/examples/format_json.py
```

Expect a sandbox ID, formatted JSON containing the values 3, 5, and 8,
and a cleanup confirmation for the same ID.

## License

[Apache License 2.0](https://github.com/stradeon/sdks/blob/main/LICENSE)
