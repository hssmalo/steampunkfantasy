"""Set up Rich consoles for SteamPunkFantasy."""

from rich.console import Console
from rich.markup import escape

stdout = Console()
stderr = Console(stderr=True)


def print_error(message: object) -> None:
    """Print an error to stderr, with the message as literal text.

    The message is data: it can carry names from Army and race files, which Rich
    would otherwise read as markup.
    """
    stderr.print(f"[red]Error:[/] {escape(str(message))}")


__all__ = ["print_error", "stderr", "stdout"]
