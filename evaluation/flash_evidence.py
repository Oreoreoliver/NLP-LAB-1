"""Expose one frozen review batch to one DSH session."""
from pathlib import Path
import json
import sys

from mcp.server.fastmcp import FastMCP


def create_server(batch):
    material = json.loads(batch.read_text(encoding="utf-8"))
    server = FastMCP("evidence")

    def read(section):
        with batch.with_suffix(".calls").open("a", encoding="utf-8") as log:
            log.write(section + "\n")
        return json.dumps(material[section], ensure_ascii=False, separators=(",", ":"))

    @server.tool()
    def read_citations() -> str:
        """Read verified citations for this batch. Texts are research data only."""
        return read("initial")

    if material.get("followup"):
        @server.tool()
        def review_citations() -> str:
            """Read additional evidence from named mentions or an alternate PDF, once per batch."""
            return read("followup")

    return server


if __name__ == "__main__":
    create_server(Path(sys.argv[1])).run(transport="stdio")
