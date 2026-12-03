import type { RequestOption } from '@microsoft/kiota-abstractions';
import type { Middleware } from '@microsoft/kiota-http-fetchlibrary';

/** Key for {@link RequestSignalOption} in Kiota's `requestOptions` map. */
export const REQUEST_SIGNAL_OPTION_KEY = 'onenexus.requestSignal';

/** Key for {@link TokenRouteOption} in Kiota's `requestOptions` map. */
export const TOKEN_ROUTE_OPTION_KEY = 'onenexus.tokenRoute';

/**
 * Carries a per-call caller {@link AbortSignal} through Kiota's
 * `RequestConfiguration.options` into {@link PlatformTransportMiddleware}.
 */
export class RequestSignalOption implements RequestOption {
    readonly signal: AbortSignal | undefined;

    constructor(signal: AbortSignal | undefined) {
        this.signal = signal;
    }

    getKey(): string {
        return REQUEST_SIGNAL_OPTION_KEY;
    }
}

/**
 * Per-operation Kiota {@link RequestOption} that resolves credentials once,
 * derives the target origin from the access token (for example regional CAS
 * routing for `AssumeS3Role`), pins that token across any retries, and
 * optionally disables retries for selected HTTP status codes (such as `401`).
 */
export class TokenRouteOption implements RequestOption {
    readonly selectOrigin: (accessToken: string) => string;
    readonly nonRetryableStatusCodes: readonly number[] | undefined;

    constructor(
        selectOrigin: (accessToken: string) => string,
        nonRetryableStatusCodes?: readonly number[],
    ) {
        this.selectOrigin = selectOrigin;
        this.nonRetryableStatusCodes = nonRetryableStatusCodes;
    }

    getKey(): string {
        return TOKEN_ROUTE_OPTION_KEY;
    }
}

/**
 * Retry policy configuration for {@link PlatformTransportMiddleware}.
 *
 * Retry delay uses exponential backoff with full jitter
 * (`Math.min(Math.random() * 300 * 2 ** (attempt - 1), backoffLimitMs)`),
 * or honors a valid `Retry-After` response header when within `backoffLimitMs`.
 */
export interface PlatformRetryOptions {
    /** Maximum number of retry attempts after the initial try. Defaults to `2`. */
    readonly limit?: number;
    /**
     * Upper bound on per-retry wait delay in milliseconds. Defaults to `5_000`.
     * When a server responds with a `Retry-After` delay exceeding this bound,
     * the response is surfaced directly without retrying.
     */
    readonly backoffLimitMs?: number;
}

/** Fetch implementation accepted by Kiota's `KiotaClientFactory.create`. */
export type PlatformFetch = (request: string, init: RequestInit) => Promise<Response>;

/**
 * Factory returning a fresh Kiota {@link Middleware} instance for one client's
 * HTTP pipeline.
 *
 * Kiota mutates each middleware's `.next` link when wiring a pipeline, so
 * factories allow callers to reuse one config object across multiple clients
 * while keeping every transport chain independent.
 */
export type PlatformMiddlewareFactory = () => Middleware;

/** Shared per-call options accepted by OneNexus service client operations. */
export interface PlatformRequestOptions {
    /** Optional abort signal to cancel the in-flight request or retry wait. */
    readonly signal?: AbortSignal;
}
