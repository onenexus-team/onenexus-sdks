import type { RequestOption } from '@microsoft/kiota-abstractions';
import type { Middleware } from '@microsoft/kiota-http-fetchlibrary';

/** Key for {@link RequestSignalOption} in Kiota's `requestOptions` map. */
export const REQUEST_SIGNAL_OPTION_KEY = 'onenexus.requestSignal';

/** Key for {@link TokenRouteOption} in Kiota's `requestOptions` map. */
export const TOKEN_ROUTE_OPTION_KEY = 'onenexus.tokenRoute';

/** Header carrying the idempotency key of a mutating operation. */
export const IDEMPOTENCY_KEY_HEADER = 'X-Nx1-Idempotency-Key';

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
 * optionally disables retries for selected HTTP status codes. A routed `401`
 * is never retried.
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

/** Per-call options accepted by mutating operations. */
export interface PlatformMutationOptions extends PlatformRequestOptions {
    /**
     * Idempotency key sent as `X-Nx1-Idempotency-Key`: 16–128 ASCII letters,
     * digits, `_`, `.` or `-`. Generated once per call when omitted and reused
     * by automatic retries. Pass the same key when you repeat a call yourself
     * (for example after a timeout) so the service applies it at most once.
     */
    readonly idempotencyKey?: string;
}
