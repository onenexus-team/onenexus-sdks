"""Async pagination helpers for OneNexus list operations."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from typing import TypeVar

TRequest = TypeVar("TRequest")
TResponse = TypeVar("TResponse")
TItem = TypeVar("TItem")


async def paginate_by_cursor(
    *,
    fetch_page: Callable[[TRequest], Awaitable[TResponse]],
    get_items: Callable[[TResponse], Iterable[TItem] | None],
    get_next_cursor: Callable[[TResponse], str | None],
    copy_with_cursor: Callable[[TRequest | None, str | None], TRequest],
    initial_request: TRequest | None = None,
) -> AsyncIterator[TItem]:
    """Iterate across cursor-paginated pages without mutating ``initial_request``.

    Stops when the service returns no cursor (``None`` or empty string) and raises
    :class:`ValueError` if a service repeats a cursor already visited.
    """
    seen: set[str] = set()
    cursor: str | None = None
    while True:
        page = await fetch_page(copy_with_cursor(initial_request, cursor))
        items = get_items(page)
        if items is not None:
            for item in items:
                yield item

        next_cursor = get_next_cursor(page)
        if not next_cursor:
            return
        if next_cursor in seen:
            raise ValueError("The service repeated a pagination cursor.")
        seen.add(next_cursor)
        cursor = next_cursor


async def paginate_by_page_number(
    *,
    fetch_page: Callable[[TRequest], Awaitable[TResponse]],
    get_items: Callable[[TResponse], Iterable[TItem] | None],
    get_total_pages: Callable[[TResponse], int | None],
    copy_with_page: Callable[[TRequest | None, int], TRequest],
    initial_request: TRequest | None = None,
    start_page: int = 1,
) -> AsyncIterator[TItem]:
    """Iterate across 1-based page-numbered responses without mutating ``initial_request``."""
    if start_page < 1:
        raise ValueError("start_page must be at least 1.")
    page_number = start_page
    while True:
        page = await fetch_page(copy_with_page(initial_request, page_number))
        items = list(get_items(page) or ())
        if not items:
            return
        for item in items:
            yield item

        total_pages = get_total_pages(page)
        if total_pages is not None and page_number >= total_pages:
            return
        page_number += 1


__all__ = ["paginate_by_cursor", "paginate_by_page_number"]
