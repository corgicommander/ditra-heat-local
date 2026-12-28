"""The point of this integration: it never reaches out."""

import ast
from pathlib import Path

SOURCE = Path(__file__).parent.parent / "custom_components" / "ditra_heat_local"
FORBIDDEN_IMPORTS = {"aiohttp", "requests", "httpx", "urllib", "http", "socket", "subprocess", "ftplib"}
FORBIDDEN_NAMES = {
    "open_connection", "create_connection", "create_datagram_endpoint", "sock_connect",
    "getaddrinfo", "async_get_clientsession", "async_create_clientsession",
    "PROTOCOL_TLS_CLIENT", "create_default_context",
}


def test_no_code_that_connects() -> None:
    files = list(SOURCE.rglob("*.py"))
    assert len(files) > 8
    for file in files:
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.Import):
                assert not {a.name.split(".")[0] for a in node.names} & FORBIDDEN_IMPORTS, file
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] not in FORBIDDEN_IMPORTS, file
                assert not {a.name for a in node.names} & FORBIDDEN_NAMES, file
            elif isinstance(node, ast.Attribute):
                assert node.attr not in FORBIDDEN_NAMES, file
