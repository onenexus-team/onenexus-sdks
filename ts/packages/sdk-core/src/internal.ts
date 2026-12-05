/**
 * Small async and HTTP helpers shared by the transport and credentials.
 *
 * Not part of the public API.
 */

import type { Clock } from './credentials/credentials.js';

/** Format accepted by `X-Nx1-Idempotency-Key` headers (16–128 ASCII chars). */
export const IDEMPOTENCY_KEY_PATTERN = /^[A-Za-z0-9_.-]{16,128}$/;

/** Active abort/deadline signal associated with a bounded Fetch `Response`. */
const responseSignals = new WeakMap<Response, AbortSignal>();

/** Options for {@link validateEndpoint} and {@link ServiceCatalog.with}. */
export interface ValidateEndpointOptions {
    /**
     * Allow non-loopback `http://` URLs. Set to `true` only for trusted
     * in-cluster internal endpoints. Defaults to `false`.
     */
    readonly allowInsecureHttp?: boolean | undefined;
}

/**
 * Accept an absolute `https` URL (or `http` on a loopback host, or any `http`
 * host when `options.allowInsecureHttp` is `true`) without credentials or
 * fragment. Returns the input unchanged.
 */
export function validateEndpoint(
    value: string,
    name: string,
    options?: ValidateEndpointOptions,
): string {
    let url: URL;
    try {
        url = new URL(value);
    } catch {
        throw new TypeError(`${name} must be an absolute URL.`);
    }
    const allowInsecureHttp = options?.allowInsecureHttp === true;
    const loopback =
        url.hostname === 'localhost' ||
        url.hostname === '[::1]' ||
        /^127(?:\.\d{1,3}){3}$/.test(url.hostname);
    if (
        !(url.protocol === 'https:' || (url.protocol === 'http:' && (allowInsecureHttp || loopback))) ||
        url.username !== '' ||
        url.password !== '' ||
        url.hash !== ''
    ) {
        const message = allowInsecureHttp
            ? `${name} must be an absolute HTTP or HTTPS URL without credentials or fragment.`
            : `${name} must be an absolute HTTPS URL or a loopback HTTP URL.`;
        throw new TypeError(message);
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

/** Whether `error` represents an abort or deadline expiration. */
export function isAbortError(error: unknown): boolean {
    return error instanceof Error && (error.name === 'AbortError' || error.name === 'TimeoutError');
}

/** Whether `error` represents an abort/deadline on `signal` (including custom `Error` reasons). */
export function isResponseAbortError(error: unknown, signal: AbortSignal | undefined): boolean {
    return isAbortError(error) || (signal?.aborted === true && error === signal.reason);
}

/** Return the active request/deadline signal bound to `response`, if any. */
export function getResponseSignal(response: Response): AbortSignal | undefined {
    return responseSignals.get(response);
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
 * after abort has its body cancelled, late rejections are suppressed, and the
 * returned response keeps `signal` active through body consumption.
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
    if (signal === undefined) return response;
    if (signal.aborted) {
        discardBody(response);
        throw abortReason(signal);
    }
    return bindResponseBodyAbort(response, signal);
}

/**
 * Wrap `response`'s body stream so reading it fails with `abortReason(signal)`
 * and cancels the upstream body if `signal` aborts before consumption finishes,
 * while preserving Fetch metadata (`url`, `redirected`, `type`) and `clone()`.
 */
function bindResponseBodyAbort(response: Response, signal: AbortSignal): Response {
    const source = response.body;
    if (source === null || response.bodyUsed || response.status < 200 || response.status > 599) {
        responseSignals.set(response, signal);
        return response;
    }

    let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
    let settled = false;
    let onAbort: (() => void) | undefined;

    const cleanup = (): void => {
        if (settled) return;
        settled = true;
        if (onAbort !== undefined) {
            signal.removeEventListener('abort', onAbort);
            onAbort = undefined;
        }
    };

    const cancelSource = (reason?: unknown): Promise<void> => {
        if (reader !== undefined) {
            const active = reader;
            reader = undefined;
            return active
                .cancel(reason)
                .catch(() => {})
                .finally(() => active.releaseLock());
        }
        return source.cancel(reason).catch(() => {});
    };

    const bounded = new ReadableStream<Uint8Array>({
        start(controller) {
            onAbort = (): void => {
                cleanup();
                const reason = abortReason(signal);
                try {
                    controller.error(reason);
                } catch {
                    // Stream may already be closed or errored.
                }
                void cancelSource(reason);
            };
            if (signal.aborted) {
                onAbort();
                return;
            }
            signal.addEventListener('abort', onAbort, { once: true });
        },
        async pull(controller) {
            if (signal.aborted) {
                cleanup();
                const reason = abortReason(signal);
                controller.error(reason);
                await cancelSource(reason);
                return;
            }
            reader ??= source.getReader();
            let chunk: ReadableStreamReadResult<Uint8Array>;
            try {
                chunk = await reader.read();
            } catch (error) {
                if (settled) return;
                cleanup();
                reader.releaseLock();
                reader = undefined;
                if (signal.aborted) {
                    controller.error(abortReason(signal));
                    return;
                }
                throw error;
            }
            if (settled) return;
            if (chunk.done) {
                cleanup();
                reader.releaseLock();
                reader = undefined;
                controller.close();
                return;
            }
            controller.enqueue(chunk.value);
        },
        cancel(reason) {
            cleanup();
            return cancelSource(reason);
        },
    });

    const wrapped = new Response(bounded, {
        status: response.status,
        statusText: response.statusText,
        headers: response.headers,
    });
    return decorateBoundedResponse(wrapped, response, signal);
}

function decorateBoundedResponse(
    target: Response,
    source: Response,
    signal: AbortSignal,
): Response {
    const { url, redirected, type } = source;
    const nativeClone = target.clone.bind(target);
    Object.defineProperties(target, {
        url: { value: url, configurable: true, enumerable: true },
        redirected: { value: redirected, configurable: true, enumerable: true },
        type: { value: type, configurable: true, enumerable: true },
        clone: {
            value: () => decorateBoundedResponse(nativeClone(), source, signal),
            configurable: true,
        },
    });
    responseSignals.set(target, signal);
    return target;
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
