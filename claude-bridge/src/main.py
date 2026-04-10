"""
main.py — Entry point for Claude Bridge.
Runs the MCP server and watchdog concurrently as asyncio tasks.
"""
import asyncio
import logging
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s — %(message)s",
    stream=sys.stdout,
)

logger = logging.getLogger("main")


async def main():
    from mcp_server import run_server
    from watchdog import run_watchdog

    logger.info("Claude Bridge starting up...")

    try:
        await asyncio.gather(
            run_server(),
            run_watchdog(),
        )
    except asyncio.CancelledError:
        logger.info("Claude Bridge shutting down.")


if __name__ == "__main__":
    asyncio.run(main())
