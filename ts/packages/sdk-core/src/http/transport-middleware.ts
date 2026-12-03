import type { RequestOption } from '@microsoft/kiota-abstractions';
import type { Middleware } from '@microsoft/kiota-http-fetchlibrary';

import type { AccessToken, ClientContext, Credentials } from '../credentials/credentials.js';
import { AuthenticationError, StaleCredentialsError } from '../credentials/credentials.js';
import {
    type PlatformRetryOptions,
    REQUEST_SIGNAL_OPTION_KEY,
    RequestSignalOption,
    TOKEN_ROUTE_OPTION_KEY,
    TokenRouteOption,
} from './options.js';

const DEFAULT_TIMEOUT_MS = 30_000;
const DEFAULT_RETRY_LIMIT = 2;
const DEFAULT_RETRY_BACKOFF_LIMIT_MS = 5_000;
const DEFAULT_RETRY_BASE_DELAY_MS = 300;
const RETRYABLE_STATUS_CODES: ReadonlySet<number> = new Set([401, 408, 429, 500, 502, 503, 504]);
const RETRY_AFTER_SECONDS_PATTERN = /^\d+(?:\.\d+)?$/;

/** Configuration for {@link PlatformTransportMiddleware}. */
export interface PlatformTransportMiddlewareOptions {
    readonly credentials: Credentials;
    readonly context: ClientContext;
    /** Per-attempt timeout in milliseconds. Defaults to `30_000`. Non-positive disables timeout. */
    readonly timeout?: number;
    /** Retry policy overrides. Defaults to `limit: 2`, `backoffLimitMs: 5_000`. */
    readonly retry?: PlatformRetryOptions;
    /** HTTP status codes that must never be retried by this transport. */
    readonly nonRetryableStatusCodes?: readonly number[];
}

/**
 * Kiota middleware implementing the OneNexus HTTP transport contract:
 *
 * - Resolves {@link Credentials} inside the retry loop on every attempt and
 *   injects the `Authorization` header (re-resolving on `401` after observing
 *   the server's `Date` header so skew-aware clocks and token refresh recover
 *   automatically, and retrying transient credential-resolution failures).
 * - Fails fast on {@link AuthenticationError} and {@link StaleCredentialsError}.
 * - Supports per-operation {@link TokenRouteOption} to resolve one token,
 *   rewrite the request origin (e.g. regional `AssumeS3Role`), pin that token
 *   across non-auth retries, and skip configured status codes.
 * - Composes caller {@link AbortSignal} (from {@link RequestSignalOption} or
 *   `requestInit.signal`) with a per-attempt timeout.
 * - Retries transient statuses (`401`, `408`, `429`, `500`, `502`, `503`, `504`)
 *   and non-abort network errors across all HTTP methods (including `POST`) with
 *   full-jitter exponential backoff, honoring valid `Retry-After` headers
 *   (delta-seconds or HTTP-date) when within `backoffLimitMs` and surfacing the
 *   response directly when `Retry-After` exceeds `backoffLimitMs`.
 */
export class PlatformTransportMiddleware implements Middleware {
    next: Middleware | undefined;

    private readonly credentials: Credentials;
    private readonly context: ClientContext;
    private readonly timeoutMs: number;
    private readonly maxRetries: number;
    private readonly backoffLimitMs: number;
    private readonly nonRetryableStatusCodes: ReadonlySet<number>;

    constructor(options: PlatformTransportMiddlewareOptions) {
        this.credentials = options.credentials;
        this.context = options.context;
        this.timeoutMs = options.timeout ?? DEFAULT_TIMEOUT_MS;
        this.maxRetries = Math.max(0, options.retry?.limit ?? DEFAULT_RETRY_LIMIT);
        this.backoffLimitMs = Math.max(
            0,
            options.retry?.backoffLimitMs ?? DEFAULT_RETRY_BACKOFF_LIMIT_MS,
        );
        this.nonRetryableStatusCodes = new Set(options.nonRetryableStatusCodes);
    }

    async execute(
        url: string,
        requestInit: RequestInit,
        requestOptions?: Record<string, RequestOption>,
    ): Promise<Response> {
        if (this.next === undefined) {
            throw new Error('PlatformTransportMiddleware requires a next middleware.');
        }

        const callerSignal = resolveCallerSignal(requestInit.signal, requestOptions);
        if (callerSignal?.aborted) {
            throw toAbortError(callerSignal);
        }

        const rawRoute = requestOptions?.[TOKEN_ROUTE_OPTION_KEY];
        const tokenRoute = rawRoute instanceof TokenRouteOption ? rawRoute : undefined;

        const nonRetryable =
            tokenRoute?.nonRetryableStatusCodes !== undefined
                ? new Set([...this.nonRetryableStatusCodes, ...tokenRoute.nonRetryableStatusCodes])
                : this.nonRetryableStatusCodes;

        let targetUrl = url;
        let pinnedToken: AccessToken | undefined;

        for (let attempt = 0; ; attempt += 1) {
            if (callerSignal?.aborted) {
                throw toAbortError(callerSignal);
            }

            const attemptSignal = composeAttemptSignal(callerSignal, this.timeoutMs);

            let token: AccessToken;
            let resolvedNewPinnedToken = false;
            try {
                if (tokenRoute !== undefined) {
                    if (pinnedToken === undefined) {
                        token = await this.credentials.resolve(this.context, attemptSignal);
                        resolvedNewPinnedToken = true;
                    } else {
                        token = pinnedToken;
                    }
                } else {
                    token = await this.credentials.resolve(this.context, attemptSignal);
                }
            } catch (error) {
                if (
                    attempt >= this.maxRetries ||
                    isNonRetryableError(error, callerSignal, attemptSignal)
                ) {
                    throw error;
                }
                await sleepWithAbort(
                    computeRetryDelayMs(attempt + 1, this.backoffLimitMs),
                    callerSignal,
                );
                continue;
            }

            if (tokenRoute !== undefined && resolvedNewPinnedToken) {
                targetUrl = rewriteOrigin(url, tokenRoute.selectOrigin(token.accessToken));
                pinnedToken = token;
            }

            const headers = withAuthorizationHeader(
                requestInit.headers,
                `${token.tokenType} ${token.accessToken}`,
            );

            let response: Response;
            try {
                response = await this.next.execute(
                    targetUrl,
                    {
                        ...requestInit,
                        headers,
                        ...(attemptSignal !== undefined && { signal: attemptSignal }),
                    },
                    requestOptions,
                );
            } catch (error) {
                if (
                    attempt >= this.maxRetries ||
                    isNonRetryableError(error, callerSignal, attemptSignal)
                ) {
                    throw error;
                }
                await sleepWithAbort(
                    computeRetryDelayMs(attempt + 1, this.backoffLimitMs),
                    callerSignal,
                );
                continue;
            }

            observeServerDate(this.context, response);

            if (
                attempt < this.maxRetries &&
                RETRYABLE_STATUS_CODES.has(response.status) &&
                !nonRetryable.has(response.status)
            ) {
                const retryAfterMs = parseRetryAfterMs(
                    response.headers.get('retry-after'),
                    this.context.clock.serverNow(),
                );
                if (retryAfterMs !== undefined && retryAfterMs > this.backoffLimitMs) {
                    return response;
                }
                const delayMs =
                    retryAfterMs ?? computeRetryDelayMs(attempt + 1, this.backoffLimitMs);
                void response.body?.cancel();
                await sleepWithAbort(delayMs, callerSignal);
                continue;
            }

            return response;
        }
    }
}

function resolveCallerSignal(
    initSignal: AbortSignal | null | undefined,
    requestOptions: Record<string, RequestOption> | undefined,
): AbortSignal | undefined {
    const rawOption = requestOptions?.[REQUEST_SIGNAL_OPTION_KEY];
    const optionSignal = rawOption instanceof RequestSignalOption ? rawOption.signal : undefined;
    const baseSignal = initSignal ?? undefined;

    if (baseSignal !== undefined && optionSignal !== undefined) {
        return AbortSignal.any([baseSignal, optionSignal]);
    }
    return optionSignal ?? baseSignal;
}

function composeAttemptSignal(
    callerSignal: AbortSignal | undefined,
    timeoutMs: number,
): AbortSignal | undefined {
    const timeoutSignal = timeoutMs > 0 ? AbortSignal.timeout(timeoutMs) : undefined;
    if (callerSignal !== undefined && timeoutSignal !== undefined) {
        return AbortSignal.any([callerSignal, timeoutSignal]);
    }
    return callerSignal ?? timeoutSignal;
}

function withAuthorizationHeader(
    headersInit: HeadersInit | undefined,
    authorization: string,
): Record<string, string> {
    const result: Record<string, string> = {};

    if (headersInit instanceof Headers) {
        headersInit.forEach((value, key) => {
            if (key.toLowerCase() !== 'authorization') {
                result[key] = value;
            }
        });
    } else if (Array.isArray(headersInit)) {
        for (const [key, value] of headersInit) {
            if (key.toLowerCase() !== 'authorization') {
                result[key] = value;
            }
        }
    } else if (headersInit !== undefined) {
        for (const [key, value] of Object.entries(headersInit)) {
            if (key.toLowerCase() !== 'authorization') {
                result[key] = value;
            }
        }
    }

    result['authorization'] = authorization;
    return result;
}

function rewriteOrigin(url: string, targetOrigin: string): string {
    const parsed = new URL(url);
    const origin = new URL(targetOrigin);
    return `${origin.origin}${parsed.pathname}${parsed.search}${parsed.hash}`;
}

function observeServerDate(context: ClientContext, response: Response): void {
    const serverDateHeader = response.headers.get('date');
    if (serverDateHeader === null) return;

    context.clock.observeServerTime(new Date(serverDateHeader));
}

function parseRetryAfterMs(headerValue: string | null, nowMs: number): number | undefined {
    if (headerValue === null) return undefined;
    const trimmed = headerValue.trim();
    if (trimmed.length === 0) return undefined;

    if (RETRY_AFTER_SECONDS_PATTERN.test(trimmed)) {
        const seconds = Number(trimmed);
        return Number.isFinite(seconds) && seconds >= 0 ? seconds * 1_000 : undefined;
    }

    const parsedDateMs = Date.parse(trimmed);
    if (Number.isNaN(parsedDateMs)) return undefined;
    return Math.max(0, parsedDateMs - nowMs);
}

function computeRetryDelayMs(attemptCount: number, backoffLimitMs: number): number {
    const exponentialDelayMs = DEFAULT_RETRY_BASE_DELAY_MS * 2 ** (attemptCount - 1);
    return Math.min(Math.random() * exponentialDelayMs, backoffLimitMs);
}

function isNonRetryableError(
    error: unknown,
    callerSignal: AbortSignal | undefined,
    attemptSignal: AbortSignal | undefined,
): boolean {
    if (callerSignal?.aborted || attemptSignal?.aborted) return true;
    if (error instanceof AuthenticationError || error instanceof StaleCredentialsError) return true;
    if (error instanceof Error && (error.name === 'AbortError' || error.name === 'TimeoutError')) {
        return true;
    }
    return false;
}

function toAbortError(signal: AbortSignal): Error {
    const reason: unknown = signal.reason;
    if (reason instanceof Error) return reason;
    return new DOMException(
        typeof reason === 'string' ? reason : 'The operation was aborted.',
        'AbortError',
    );
}

function sleepWithAbort(delayMs: number, signal: AbortSignal | undefined): Promise<void> {
    if (signal?.aborted) {
        return Promise.reject(toAbortError(signal));
    }
    if (delayMs <= 0) {
        return Promise.resolve();
    }
    return new Promise<void>((resolve, reject) => {
        const onAbort = (): void => {
            clearTimeout(timer);
            reject(signal !== undefined ? toAbortError(signal) : new DOMException('Aborted', 'AbortError'));
        };
        const timer = setTimeout(() => {
            signal?.removeEventListener('abort', onAbort);
            resolve();
        }, delayMs);
        signal?.addEventListener('abort', onAbort, { once: true });
    });
}
