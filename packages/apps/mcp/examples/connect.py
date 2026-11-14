"""Run the packaged MCP browser-login client from a workspace checkout."""

from knoria_mcp.connect import BrowserLogin, SessionTokens, connect, main, provider

__all__ = ["BrowserLogin", "SessionTokens", "connect", "main", "provider"]

if __name__ == "__main__":
    main()
