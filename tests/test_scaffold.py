def test_package_imports():
    import ubc_mcp
    import ubc_mcp.auth

    assert ubc_mcp is not None
    assert ubc_mcp.auth is not None
