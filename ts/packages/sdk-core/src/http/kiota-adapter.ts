import {
    AnonymousAuthenticationProvider,
    ParseNodeFactoryRegistry,
    SerializationWriterFactoryRegistry,
} from '@microsoft/kiota-abstractions';
import {
    FetchRequestAdapter,
    KiotaClientFactory,
    type Middleware,
} from '@microsoft/kiota-http-fetchlibrary';

import type { ClientContext, Credentials } from '../credentials/credentials.js';
import {
    PlatformJsonParseNodeFactory,
    PlatformJsonSerializationWriterFactory,
} from './json-serialization.js';
import type {
    PlatformFetch,
    PlatformMiddlewareFactory,
    PlatformRetryOptions,
} from './options.js';
import { ProblemDetailsMiddleware } from './problem-middleware.js';
import { PlatformTransportMiddleware } from './transport-middleware.js';

/** Configuration for {@link createKiotaAdapter}. */
export interface CreateKiotaAdapterOptions {
    readonly baseUrl: string;
    readonly credentials: Credentials;
    readonly context: ClientContext;
    /** Per-attempt timeout in milliseconds. Defaults to `30_000`. */
    readonly timeout?: number;
    /** Retry policy overrides. Defaults to `limit: 2`, `backoffLimitMs: 5_000`. */
    readonly retry?: PlatformRetryOptions;
    /** HTTP status codes that must never be retried by this adapter. */
    readonly nonRetryableStatusCodes?: readonly number[];
    /** Custom Fetch implementation passed to `KiotaClientFactory.create`. */
    readonly fetch?: PlatformFetch;
    /**
     * Factories producing additional Kiota middlewares inserted after
     * {@link PlatformTransportMiddleware} (so they execute once per HTTP
     * attempt, after auth and URL routing are applied, and before Fetch runs).
     * Each adapter invokes the factories to build its own independent chain.
     */
    readonly middlewares?: readonly PlatformMiddlewareFactory[];
}

/**
 * Build a Kiota {@link FetchRequestAdapter} wired with the OneNexus
 * authentication, clock-skew observation, retry/jitter, timeout, and RFC 9457
 * Problem Details middleware stack plus isolated JSON serialization registries.
 */
export function createKiotaAdapter(config: CreateKiotaAdapterOptions): FetchRequestAdapter {
    const customMiddlewares = (config.middlewares ?? []).map((createMiddleware) =>
        createMiddleware(),
    );
    const middlewares: Middleware[] = [
        new ProblemDetailsMiddleware(),
        new PlatformTransportMiddleware({
            credentials: config.credentials,
            context: config.context,
            ...(config.timeout !== undefined && { timeout: config.timeout }),
            ...(config.retry !== undefined && { retry: config.retry }),
            ...(config.nonRetryableStatusCodes !== undefined && {
                nonRetryableStatusCodes: config.nonRetryableStatusCodes,
            }),
        }),
        ...customMiddlewares,
    ];

    const httpClient = KiotaClientFactory.create(config.fetch, middlewares);

    const parseNodeFactory = new ParseNodeFactoryRegistry();
    const jsonParseNodeFactory = new PlatformJsonParseNodeFactory();
    parseNodeFactory.contentTypeAssociatedFactories.set(
        jsonParseNodeFactory.getValidContentType(),
        jsonParseNodeFactory,
    );
    parseNodeFactory.contentTypeAssociatedFactories.set(
        'application/problem+json',
        jsonParseNodeFactory,
    );

    const serializationWriterFactory = new SerializationWriterFactoryRegistry();
    const jsonSerializationWriterFactory = new PlatformJsonSerializationWriterFactory();
    serializationWriterFactory.contentTypeAssociatedFactories.set(
        jsonSerializationWriterFactory.getValidContentType(),
        jsonSerializationWriterFactory,
    );

    const adapter = new FetchRequestAdapter(
        new AnonymousAuthenticationProvider(),
        parseNodeFactory,
        serializationWriterFactory,
        httpClient,
    );
    adapter.baseUrl = config.baseUrl.replace(/\/$/, '');
    return adapter;
}
