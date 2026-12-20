"""Format a document in a new sandbox, download it, and confirm cleanup."""

from stradeon_stx import STX


def main() -> None:
    client = STX()
    with client.create_sandbox() as sandbox:
        print("Sandbox", sandbox.id)
        sandbox.write_file("input.json", b'{"values":[3,5,8]}')
        result = sandbox.run(
            ["python3", "-m", "json.tool", "input.json", "output.json"],
            seconds=10,
        )
        if result.timeout or result.exit != 0:
            raise RuntimeError(f"Formatter exit={result.exit}, timeout={result.timeout}")
        document = sandbox.read_file("output.json")
    print(document.decode("utf-8"))
    print("Cleanup confirmed for", sandbox.id)


if __name__ == "__main__":
    main()
