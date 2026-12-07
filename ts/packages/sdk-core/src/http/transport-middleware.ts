import type { RequestOption } from '@microsoft/kiota-abstractions';
import type { Middleware } from '@microsoft/kiota-http-fetchlibrary';

import type { AccessToken, ClientContext, Credentials } from '../credentials/credentials.js';
import { AuthenticationError, StaleCredentialsError } from '../credentials/credentials.js';
import {
    abortReason,
    combineSignals,
    deadlineSignal,
    discardBody,
    IDEMPOTENCY_KEY_PATTERN,
    isAbortError,
    observeServerDate,
    raceAbort,
    raceAbortResponse,
    sleep as defaultSleep,
} from '../internal.js';
import {
    IDEMPOTENCY_KEY_HEADER,
    REQUEST_SIGNAL_OPTION_KEY,
    RequestSignalOption,
    TOKEN_ROUTE_OPTION_KEY,
    TokenRouteOption,
} from './options.js';

const DEFAULT_TIMEOUT_MS = 30_000;
const DEFAULT_MAX_RETRIES = 2;
const DEFAULT_MAX_RETRY_DELAY_MS = 5_000;
const RETRY_BASE_DELAY_MS = 300;
const RETRYABLE_STATUS_CODES: ReadonlySet<number> = new Set([408, 429, 500, 502, 503, 504]);
const SAFE_METHODS: ReadonlySet<string> = new Set(['GET', 'HEAD', 'OPTIONS']);
const RETRY_AFTER_SECONDS_PATTERN = /^\d+(?:\.\d+)?$/;

/** Configuration for {@link PlatformTransportMiddleware}. */
export interface PlatformTransportMiddlewareOptions {
    readonly credentials: Credentials;
    readonly context: ClientContext;
    /**
     * Total time budget in ms for one logical call: credential resolution,
     * every attempt and every retry wait. Defaults to `30_000`; `Infinity`
     * disables it.
     */
    readonly timeoutMs?: number;
    /** Retries after the first attempt. Defaults to `2`. */
    readonly maxRetries?: number;
    /** Longest retry wait in ms; a longer `Retry-After` returns the response. Defaults to `5_000`. */
    readonly maxRetryDelayMs?: number;
    /** HTTP status codes that must never be retried by this transport. */
    readonly nonRetryableStatusCodes?: readonly number[];
    /** Retry wait. Defaults to a timer that rejects when `signal` aborts; replace in tests. */
    readonly sleep?: (delayMs: number, signal: AbortSignal | undefined) => Promise<void>;
}

/**
 * Kiota middleware implementing the OneNexus HTTP transport contract:
 *
 * - One deadline (`timeoutMs`) bounds the whole logical call, combined with
 *   the caller {@link AbortSignal}. A deadline abort surfaces as a `TimeoutError`.
 * - Resolves {@link Credentials} per attempt; {@link AuthenticationError} and
 *   {@link StaleCredentialsError} fail fast.
 * - Records the server `Date` header of every response into the shared clock.
 * - On `401`, invalidates the refused token ({@link Credentials.invalidate}),
 *   then retries at most once per call only if re-resolving credentials
 *   produces a new token (never on routed requests).
 * - Retries `408`, `429`, `500`, `502`, `503`, `504` and network errors on
 *   replayable calls (safe methods or requests carrying `X-Nx1-Idempotency-Key`)
 *   with full-jitter backoff and `Retry-After` support.
 */
export class PlatformTransportMiddleware implements Middleware {
    next: Middleware | undefined;

    private readonly credentials: Credentials;
    private readonly context: ClientContext;
    private readonly timeoutMs: number;
    private readonly maxRetries: number;
    private readonly maxRetryDelayMs: number;
    private readonly nonRetryableStatusCodes: ReadonlySet<number>;
    private readonly sleep: (delayMs: number, signal: AbortSignal | undefined) => Promise<void>;

    constructor(options: PlatformTransportMiddlewareOptions) {
        this.credentials = options.credentials;
        this.context = options.context;
        this.timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
        this.maxRetries = Math.max(0, options.maxRetries ?? DEFAULT_MAX_RETRIES);
        this.maxRetryDelayMs = Math.max(0, options.maxRetryDelayMs ?? DEFAULT_MAX_RETRY_DELAY_MS);
        this.nonRetryableStatusCodes = new Set(options.nonRetryableStatusCodes);
        this.sleep = options.sleep ?? defaultSleep;
    }

    async execute(
        url: string,
        requestInit: RequestInit,
        requestOptions?: Record<string, RequestOption>,
    ): Promise<Response> {
        const next = this.next;
        if (next === undefined) {
            throw new Error('PlatformTransportMiddleware requires a next middleware.');
        }

        const callerSignal = resolveCallerSignal(requestInit.signal, requestOptions);
        if (callerSignal?.aborted) throw abortReason(callerSignal);
        const signal = combineSignals(callerSignal, deadlineSignal(this.timeoutMs));

        const rawRoute = requestOptions?.[TOKEN_ROUTE_OPTION_KEY];
        const route = rawRoute instanceof TokenRouteOption ? rawRoute : undefined;
        const nonRetryable =
            route?.nonRetryableStatusCodes !== undefined
                ? new Set([...this.nonRetryableStatusCodes, ...route.nonRetryableStatusCodes])
                : this.nonRetryableStatusCodes;
        const idempotencyHeader = new Headers(requestInit.headers).get(IDEMPOTENCY_KEY_HEADER);
        if (idempotencyHeader !== null && !IDEMPOTENCY_KEY_PATTERN.test(idempotencyHeader)) {
            throw new TypeError(
                'idempotencyKey must be 16–128 ASCII letters, digits, underscores, dots or hyphens.',
            );
        }
        const replayable =
            SAFE_METHODS.has((requestInit.method ?? 'GET').toUpperCase()) ||
            idempotencyHeader !== null;

        let targetUrl = url;
        let pinnedToken: AccessToken | undefined;
        let replacementToken: AccessToken | undefined;
        let retriedUnauthorized = false;

        for (let attempt = 0; ; attempt += 1) {
            let token: AccessToken;
            if (pinnedToken !== undefined) {
                token = pinnedToken;
            } else if (replacementToken !== undefined) {
                token = replacementToken;
                replacementToken = undefined;
            } else {
                try {
                    token = await raceAbort(
                        this.credentials.resolve(this.context, signal),
                        signal,
                    );
                } catch (error) {
                    if (attempt >= this.maxRetries || isTerminalCredentialError(error, signal)) {
                        throw error;
                    }
                    await this.sleep(this.backoffMs(attempt), signal);
                    continue;
                }
                if (route !== undefined) {
                    targetUrl = rewriteOrigin(url, route.selectOrigin(token.accessToken));
                    pinnedToken = token;
                }
            }

            let response: Response;
            try {
                response = await raceAbortResponse(
                    next.execute(
                        targetUrl,
                        {
                            ...requestInit,
                            headers: withAuthorizationHeader(
                                requestInit.headers,
                                `${token.tokenType} ${token.accessToken}`,
                            ),
                            ...(signal !== undefined && { signal }),
                        },
                        requestOptions,
                    ),
                    signal,
                );
            } catch (error) {
                if (signal?.aborted) throw abortReason(signal);
                if (attempt >= this.maxRetries || !replayable || isAbortError(error)) throw error;
                await this.sleep(this.backoffMs(attempt), signal);
                continue;
            }

            observeServerDate(this.context.clock, response);
            if (response.status === 401) this.credentials.invalidate?.(token);
            if (
                response.ok ||
                attempt >= this.maxRetries ||
                nonRetryable.has(response.status)
            ) {
                return response;
            }

            if (response.status === 401) {
                if (route !== undefined || retriedUnauthorized) return response;
                retriedUnauthorized = true;
                let replacement: AccessToken;
                try {
                    replacement = await raceAbort(
                        this.credentials.resolve(this.context, signal),
                        signal,
                    );
                } catch (error) {
                    discardBody(response);
                    throw error;
                }
                if (replacement.accessToken === token.accessToken) return response;
                discardBody(response);
                replacementToken = replacement;
                continue;
            }

            if (!replayable || !RETRYABLE_STATUS_CODES.has(response.status)) return response;
            const retryAfterMs = parseRetryAfterMs(
                response.headers.get('retry-after'),
                this.context.clock.serverNow(),
            );
            const delayMs = retryAfterMs ?? this.backoffMs(attempt);
            if (delayMs > this.maxRetryDelayMs) return response;
            discardBody(response);
            await this.sleep(delayMs, signal);
        }
    }

    /** Full-jitter exponential backoff for zero-based retry `attempt`. */
    private backoffMs(attempt: number): number {
        return (
            Math.random() *
            Math.min(RETRY_BASE_DELAY_MS * 2 ** Math.min(attempt, 30), this.maxRetryDelayMs)
        );
    }
}

function resolveCallerSignal(
    initSignal: AbortSignal | null | undefined,
    requestOptions: Record<string, RequestOption> | undefined,
): AbortSignal | undefined {
    const rawOption = requestOptions?.[REQUEST_SIGNAL_OPTION_KEY];
    const optionSignal = rawOption instanceof RequestSignalOption ? rawOption.signal : undefined;
    return combineSignals(initSignal, optionSignal);
}

function withAuthorizationHeader(
    headersInit: HeadersInit | undefined,
    authorization: string,
): Record<string, string> {
    const result: Record<string, string> = {};
    new Headers(headersInit).forEach((value, key) => {
        if (key !== 'authorization') result[key] = value;
    });
    result['authorization'] = authorization;
    return result;
}

function rewriteOrigin(url: string, targetOrigin: string): string {
    const parsed = new URL(url);
    const origin = new URL(targetOrigin);
    return `${origin.origin}${parsed.pathname}${parsed.search}${parsed.hash}`;
}

function parseRetryAfterMs(headerValue: string | null, nowMs: number): number | undefined {
    if (headerValue === null) return undefined;
    const trimmed = headerValue.trim();
    if (trimmed.length === 0) return undefined;

    if (RETRY_AFTER_SECONDS_PATTERN.test(trimmed)) {
        return Number(trimmed) * 1_000;
    }

    const parsedDateMs = Date.parse(trimmed);
    if (Number.isNaN(parsedDateMs)) return undefined;
    return Math.max(0, parsedDateMs - nowMs);
}

function isTerminalCredentialError(error: unknown, signal: AbortSignal | undefined): boolean {
    return (
        signal?.aborted === true ||
        error instanceof AuthenticationError ||
        error instanceof StaleCredentialsError ||
        isAbortError(error)
    );
}
