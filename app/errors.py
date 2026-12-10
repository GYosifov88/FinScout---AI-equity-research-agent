"""What an error may tell the client.

A third-party exception's message can hold local paths, URLs, account or request IDs. Run errors
reach the API response, the report, Telegram and Google Sheets, so they get the exception's type
only, and the log gets the rest. Messages this codebase writes itself are kept as they are.
"""

import logging


def public_reason(e: BaseException, log: logging.Logger, context: str) -> str:
    """`e`'s type name, for the client. Its message and traceback go to `log`."""
    log.warning("%s: %s: %s", context, type(e).__name__, e, exc_info=e)
    return type(e).__name__
