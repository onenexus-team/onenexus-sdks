import type { Parsable, RequestConfiguration, RequestOption } from '@microsoft/kiota-abstractions';
import type { FetchRequestAdapter } from '@microsoft/kiota-http-fetchlibrary';

import type { ClientContext, Credentials } from './credentials/credentials.js';
import { SystemClock } from './credentials/credentials.js';
import { createKiotaAdapter } from './http/kiota-adapter.js';
import {
    type PlatformFetch,
    type PlatformMiddlewareFactory,
    type PlatformRequestOptions,
    type PlatformRetryOptions,
    RequestSignalOption,
} from './http/options.js';

const DEFAULT_REFRESH_LEEWAY_MS = 30_000;

/** Shared construction fields for generated service clients. */
export interface ClientBaseConfig {
    readonly baseUrl: string;
    readonly credentials: Credentials;
    readonly context?: ClientContext;
    /** Preemptive credential refresh window in milliseconds. Defaults to 30_000. */
    readonly refreshLeewayMs?: number;
    /** Per-attempt timeout in milliseconds. Defaults to 30_000. */
    readonly timeout?: number;
    /** Retry policy overrides. Defaults to 2 retries with 5_000 ms backoff cap. */
    readonly retry?: PlatformRetryOptions;
    /** Optional custom Fetch implementation forwarded to Kiota's `HttpClient`. */
    readonly fetch?: PlatformFetch;
    /**
     * Factories producing additional Kiota middlewares executed inside each
     * HTTP attempt. Invoked per client so shared configs never share
     * middleware `.next` links across clients.
     */
    readonly middlewares?: readonly PlatformMiddlewareFactory[];
}

/** Extra per-operation Kiota configuration passed by service client facades. */
export interface ServiceRequestExtras {
    readonly headers?: Record<string, string | string[]>;
    readonly options?: readonly RequestOption[];
}

/**
 * Base class for generated OneNexus service clients.
 *
 * Owns the per-client context (including the skew-aware clock), builds the
 * shared Kiota {@link FetchRequestAdapter}, and provides helpers for building
 * per-call {@link RequestConfiguration} values and unwrapping required
 * responses.
 */
export abstract class ClientBase {
    protected readonly baseUrl: string;
    protected readonly credentials: Credentials;
    protected readonly context: ClientContext;
    protected readonly adapter: FetchRequestAdapter;

    protected constructor(config: ClientBaseConfig) {
        this.baseUrl = config.baseUrl;
        this.credentials = config.credentials;
        this.context = {
            ...(config.context ?? {
                clock: new SystemClock(),
                refreshLeewayMs: DEFAULT_REFRESH_LEEWAY_MS,
            }),
            refreshLeewayMs:
                config.refreshLeewayMs ?? config.context?.refreshLeewayMs ?? DEFAULT_REFRESH_LEEWAY_MS,
        };
        this.adapter = createKiotaAdapter({
            baseUrl: this.baseUrl,
            credentials: this.credentials,
            context: this.context,
            ...(config.timeout !== undefined && { timeout: config.timeout }),
            ...(config.retry !== undefined && { retry: config.retry }),
            ...(config.fetch !== undefined && { fetch: config.fetch }),
            ...(config.middlewares !== undefined && { middlewares: config.middlewares }),
        });
    }

    protected requestConfig(
        options?: PlatformRequestOptions,
        extra?: ServiceRequestExtras,
    ): RequestConfiguration<object> | undefined {
        const requestOptions: RequestOption[] = [];
        if (options?.signal !== undefined) {
            requestOptions.push(new RequestSignalOption(options.signal));
        }
        if (extra?.options !== undefined) {
            requestOptions.push(...extra.options);
        }

        const hasHeaders = extra?.headers !== undefined;
        const hasOptions = requestOptions.length > 0;
        if (!hasHeaders && !hasOptions) {
            return undefined;
        }

        return {
            ...(hasHeaders && { headers: extra.headers }),
            ...(hasOptions && { options: requestOptions }),
        };
    }

    protected async required<TResponse extends Parsable>(
        promise: Promise<Parsable | undefined>,
    ): Promise<TResponse> {
        const result = await promise;
        if (result === undefined || result === null) {
            throw new Error(
                'Server returned an empty or null response body for an operation that requires a payload.',
            );
        }
        return result as TResponse;
    }
}
