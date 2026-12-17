def test_server_imports():
    from rebal import server
    assert server.mcp is not None
