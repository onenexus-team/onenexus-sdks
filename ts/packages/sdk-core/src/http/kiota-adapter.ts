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

import {
    PlatformJsonParseNodeFactory,
    PlatformJsonSerializationWriterFactory,
} from './json-serialization.js';
import type { PlatformFetch, PlatformMiddlewareFactory } from './options.js';
import { ProblemDetailsMiddleware } from './problem-middleware.js';
import {
    PlatformTransportMiddleware,
    type PlatformTransportMiddlewareOptions,
} from './transport-middleware.js';

/** Configuration for {@link createKiotaAdapter}. */
export interface CreateKiotaAdapterOptions extends PlatformTransportMiddlewareOptions {
    readonly baseUrl: string;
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
        new PlatformTransportMiddleware(config),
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
