"""Stdio transport for MCP clients. Always requires the running GUI."""
from multiprocessing import freeze_support

if __name__ == "__main__":
    freeze_support()
    from prism.bridge import main
    main()
