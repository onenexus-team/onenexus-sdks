/**
 * Small async and HTTP helpers shared by the transport and credentials.
 *
 * Not part of the public API.
 */

import type { Clock } from './credentials/credentials.js';

/** Format accepted by `X-Nx1-Idempotency-Key` headers (16–128 ASCII chars). */
export const IDEMPOTENCY_KEY_PATTERN = /^[A-Za-z0-9_.-]{16,128}$/;

/**
 * Accept an absolute `https` URL (or `http` on a loopback host) without
 * credentials or fragment. Returns the input unchanged.
 */
export function validateEndpoint(value: string, name: string): string {
    let url: URL;
    try {
        url = new URL(value);
    } catch {
        throw new TypeError(`${name} must be an absolute URL.`);
    }
    const loopback =
        url.hostname === 'localhost' ||
        url.hostname === '[::1]' ||
        /^127(?:\.\d{1,3}){3}$/.test(url.hostname);
    if (
        !(url.protocol === 'https:' || (url.protocol === 'http:' && loopback)) ||
        url.username !== '' ||
        url.password !== '' ||
        url.hash !== ''
    ) {
        throw new TypeError(`${name} must be an absolute HTTPS URL or a loopback HTTP URL.`);
    }
    return value;
}

/** The error an aborted signal should surface: its reason, or a standard `AbortError`. */
export function abortReason(signal: AbortSignal): Error {
    const reason: unknown = signal.reason;
    if (reason instanceof Error) return reason;
    return new DOMException(
        typeof reason === 'string' ? reason : 'The operation was aborted.',
        'AbortError',
    );
}

/**
 * Wait for `promise`, but stop waiting when `signal` aborts.
 *
 * Only this caller stops waiting; the promise itself keeps running, so a
 * shared operation (such as a token refresh) is never cancelled by one caller.
 */
export function raceAbort<T>(promise: Promise<T>, signal: AbortSignal | undefined): Promise<T> {
    if (signal === undefined) return promise;
    if (signal.aborted) return Promise.reject(abortReason(signal));
    return new Promise<T>((resolve, reject) => {
        const onAbort = (): void => reject(abortReason(signal));
        signal.addEventListener('abort', onAbort, { once: true });
        void promise
            .then(resolve, reject)
            .finally(() => signal.removeEventListener('abort', onAbort));
    });
}

/**
 * Wait for a `Response`-producing promise while honoring `signal`, even if the
 * underlying `fetch` or middleware ignores `signal`. Any response that arrives
 * after abort has its body cancelled, and late rejections are suppressed.
 */
export async function raceAbortResponse(
    promise: Promise<Response>,
    signal: AbortSignal | undefined,
): Promise<Response> {
    let response: Response;
    try {
        response = await raceAbort(promise, signal);
    } catch (error) {
        if (signal?.aborted) {
            void promise.then(
                (lateResponse) => discardBody(lateResponse),
                () => {},
            );
            throw abortReason(signal);
        }
        throw error;
    }
    if (signal?.aborted) {
        discardBody(response);
        throw abortReason(signal);
    }
    return response;
}

/** Wait `delayMs`, rejecting early with the abort reason when `signal` aborts. */
export function sleep(delayMs: number, signal: AbortSignal | undefined): Promise<void> {
    if (signal?.aborted) return Promise.reject(abortReason(signal));
    if (delayMs <= 0) return Promise.resolve();
    return new Promise<void>((resolve, reject) => {
        const onAbort = (): void => {
            clearTimeout(timer);
            reject(abortReason(signal as AbortSignal));
        };
        const timer = setTimeout(() => {
            signal?.removeEventListener('abort', onAbort);
            resolve();
        }, delayMs);
        signal?.addEventListener('abort', onAbort, { once: true });
    });
}

/** Combine optional signals into one that aborts when any of them does. */
export function combineSignals(
    ...signals: readonly (AbortSignal | null | undefined)[]
): AbortSignal | undefined {
    const present = signals.filter((signal): signal is AbortSignal => signal != null);
    return present.length <= 1 ? present[0] : AbortSignal.any(present);
}

/** A signal that aborts with a `TimeoutError` after `timeoutMs`; `Infinity` means no deadline. */
export function deadlineSignal(timeoutMs: number): AbortSignal | undefined {
    return Number.isFinite(timeoutMs) ? AbortSignal.timeout(timeoutMs) : undefined;
}

/** Record the server's `Date` header (if any) so token expiry uses server time. */
export function observeServerDate(clock: Clock, response: Response): void {
    const header = response.headers.get('date');
    if (header !== null) clock.observeServerTime(new Date(header));
}

/** Release an unread response body without surfacing cancellation failures. */
export function discardBody(response: Response): void {
    void response.body?.cancel().catch(() => {});
}
