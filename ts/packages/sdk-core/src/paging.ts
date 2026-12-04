/**
 * Async iterators that read every page of a paginated list operation.
 *
 * Each iteration copies the caller's request so the original object is never
 * mutated and the same sequence can be iterated again.
 */

export interface CursorPageOptions<TRequest extends object, TPage, TItem> {
    readonly request: TRequest;
    readonly setCursor: (request: TRequest, cursor: string | undefined) => void;
    readonly readPage: (request: TRequest) => Promise<TPage>;
    readonly items: (page: TPage) => readonly TItem[] | undefined | null;
    readonly nextCursor: (page: TPage) => string | undefined | null;
}

/**
 * Yield every item across cursor-paginated pages until a page returns an empty
 * cursor. Throws if the service repeats a previously seen cursor.
 */
export async function* paginateByCursor<TRequest extends object, TPage, TItem>(
    options: CursorPageOptions<TRequest, TPage, TItem>,
): AsyncIterableIterator<TItem> {
    const copy: TRequest = { ...options.request };
    const seen = new Set<string>();
    let cursor: string | undefined;

    for (;;) {
        options.setCursor(copy, cursor);
        const page = await options.readPage(copy);
        const rows = options.items(page);
        if (rows) {
            for (const item of rows) {
                yield item;
            }
        }
        const next = options.nextCursor(page);
        if (next === undefined || next === null || next.length === 0) {
            return;
        }
        if (seen.has(next)) {
            throw new Error('The service repeated a pagination cursor.');
        }
        seen.add(next);
        cursor = next;
    }
}

export interface PageNumberOptions<TRequest extends object, TPage, TItem> {
    readonly request: TRequest;
    readonly setPage: (request: TRequest, page: number) => void;
    readonly readPage: (request: TRequest) => Promise<TPage>;
    readonly items: (page: TPage) => readonly TItem[] | undefined | null;
    readonly totalPages: (page: TPage) => number | undefined | null;
}

/**
 * Yield every item across 1-based numbered pages until `totalPages` is reached
 * or a page returns no items. A missing `totalPages` ends the listing after the
 * first page.
 */
export async function* paginateByPageNumber<TRequest extends object, TPage, TItem>(
    options: PageNumberOptions<TRequest, TPage, TItem>,
): AsyncIterableIterator<TItem> {
    const copy: TRequest = { ...options.request };

    for (let pageNumber = 1; ; pageNumber += 1) {
        options.setPage(copy, pageNumber);
        const page = await options.readPage(copy);
        const rows = options.items(page);
        if (!rows || rows.length === 0) {
            return;
        }
        for (const item of rows) {
            yield item;
        }
        if (pageNumber >= (options.totalPages(page) ?? 0)) {
            return;
        }
    }
}
