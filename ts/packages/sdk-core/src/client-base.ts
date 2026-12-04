import type { Parsable, RequestConfiguration, RequestOption } from '@microsoft/kiota-abstractions';
import type { FetchRequestAdapter } from '@microsoft/kiota-http-fetchlibrary';

import type { ClientContext, Credentials } from './credentials/credentials.js';
import { createKiotaAdapter } from './http/kiota-adapter.js';
import {
    IDEMPOTENCY_KEY_HEADER,
    type PlatformMutationOptions,
    type PlatformRequestOptions,
    RequestSignalOption,
} from './http/options.js';
import { IDEMPOTENCY_KEY_PATTERN } from './internal.js';
import { OneNexusSdk } from './sdk.js';

const MOVED_TO_SDK_OPTIONS: Readonly<Record<string, string>> = {
    fetch: 'sdk.fetch',
    retry: 'sdk.maxRetries / sdk.maxRetryDelayMs',
    timeout: 'sdk.timeoutMs',
    timeoutMs: 'sdk.timeoutMs',
    refreshLeewayMs: 'sdk.context.refreshLeewayMs',
    maxRetries: 'sdk.maxRetries',
    maxRetryDelayMs: 'sdk.maxRetryDelayMs',
    context: 'sdk.context',
    middlewares: 'sdk.middlewares',
};

/** Construction options shared by OneNexus service clients. */
export interface ServiceClientOptions {
    /** Source of the `Authorization` token for every request. */
    readonly credentials: Credentials;
    /**
     * Shared SDK root providing fetch, clock, timeout, retries and endpoints.
     * Defaults to a new `OneNexusSdk()` with default settings.
     */
    readonly sdk?: OneNexusSdk;
    /** Explicit service URL. Overrides the SDK catalog and the service default. */
    readonly baseUrl?: string;
}

/** How a service client finds its endpoint when `baseUrl` is omitted. */
export interface ServiceDescriptor {
    /** Catalog key, e.g. `cas`. */
    readonly name: string;
    /** Catalog key tried when `name` is not configured. */
    readonly fallbackName?: string;
    /** Endpoint used when the catalog has neither name. */
    readonly defaultEndpoint?: string;
    /** Allow non-loopback `http://` endpoints (for trusted in-cluster internal services). */
    readonly allowInsecureHttp?: boolean;
}

/** Extra per-operation Kiota configuration passed by service client facades. */
export interface ServiceRequestExtras {
    readonly headers?: Record<string, string | string[]>;
    readonly options?: readonly RequestOption[];
}

/**
 * Return `key` when it is a valid idempotency key, or a new random one when
 * `key` is omitted. Valid keys are 16–128 ASCII letters, digits, `_`, `.`, `-`.
 */
export function idempotencyKey(key?: string): string {
    const value = key ?? globalThis.crypto.randomUUID();
    if (!IDEMPOTENCY_KEY_PATTERN.test(value)) {
        throw new TypeError(
            'idempotencyKey must be 16–128 ASCII letters, digits, underscores, dots or hyphens.',
        );
    }
    return value;
}

/**
 * Base class for generated OneNexus service clients.
 *
 * Resolves the endpoint and builds the Kiota {@link FetchRequestAdapter} from
 * a shared {@link OneNexusSdk}, and provides helpers for per-call
 * {@link RequestConfiguration} values and required responses.
 */
export abstract class ClientBase {
    protected readonly baseUrl: string;
    protected readonly credentials: Credentials;
    protected readonly context: ClientContext;
    protected readonly adapter: FetchRequestAdapter;

    protected constructor(options: ServiceClientOptions, service: ServiceDescriptor) {
        const optionRecord = options as unknown as Record<string, unknown>;
        const movedOptions = Object.entries(MOVED_TO_SDK_OPTIONS).filter(
            ([key]) => optionRecord[key] !== undefined,
        );
        if (movedOptions.length > 0) {
            const detail = movedOptions
                .map(([key, replacement]) => `'${key}' -> ${replacement}`)
                .join(', ');
            throw new TypeError(
                `Service client option(s) moved to OneNexusSdk (${detail}). ` +
                    'Configure them on `new OneNexusSdk({ ... })` and pass `{ sdk }` to the client.',
            );
        }

        const sdk = options.sdk ?? new OneNexusSdk();
        this.baseUrl = sdk.resolveEndpoint(service.name, {
            explicit: options.baseUrl,
            fallbackServiceName: service.fallbackName,
            defaultEndpoint: service.defaultEndpoint,
            allowInsecureHttp: service.allowInsecureHttp,
        });
        this.credentials = options.credentials;
        this.context = sdk.context;
        this.adapter = createKiotaAdapter({
            baseUrl: this.baseUrl,
            credentials: this.credentials,
            context: sdk.context,
            fetch: sdk.fetch,
            timeoutMs: sdk.timeoutMs,
            maxRetries: sdk.maxRetries,
            maxRetryDelayMs: sdk.maxRetryDelayMs,
            middlewares: sdk.middlewares,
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

    /**
     * Request configuration for a mutating operation: the caller's (validated)
     * idempotency key or a new one. Built once per call, so automatic retries
     * resend the same key.
     */
    protected mutationConfig(options?: PlatformMutationOptions): RequestConfiguration<object> {
        const key = options?.idempotencyKey ?? globalThis.crypto.randomUUID();
        return this.requestConfig(options, {
            headers: { [IDEMPOTENCY_KEY_HEADER]: key },
        }) as RequestConfiguration<object>;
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
