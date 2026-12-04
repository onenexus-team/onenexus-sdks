import type { ClientContext } from './credentials/credentials.js';
import { SystemClock } from './credentials/credentials.js';
import {
    PrivateKeyJwtCredentials,
    type PrivateKeyJwtCredentialsConfig,
} from './credentials/private-key-jwt.js';
import {
    TokenGrantCredentials,
    type TokenGrantCredentialsConfig,
} from './credentials/token-credentials.js';
import {
    WorkloadIdentityCredentials,
    type WorkloadIdentityCredentialsConfig,
} from './credentials/workload-identity.js';
import type { PlatformFetch, PlatformMiddlewareFactory } from './http/options.js';
import { validateEndpoint, type ValidateEndpointOptions } from './internal.js';

export { validateEndpoint, type ValidateEndpointOptions } from './internal.js';

/** Service catalog key for the CAS customer API and the default OIDC issuer. */
export const CAS_SERVICE_NAME = 'cas';

/** Endpoint used for CAS (and as the OIDC issuer) when nothing else is configured. */
export const DEFAULT_CAS_ENDPOINT = 'https://auth.onenexus.cloud';

const DEFAULT_REFRESH_LEEWAY_MS = 30_000;
const DEFAULT_TIMEOUT_MS = 30_000;
const DEFAULT_MAX_RETRIES = 2;
const DEFAULT_MAX_RETRY_DELAY_MS = 5_000;

/**
 * An immutable map of OneNexus service names to base endpoint URLs. Names are
 * case-insensitive.
 *
 * @example
 * ```ts
 * const endpoints = ServiceCatalog.create()
 *     .with('cas', 'https://auth.acme.com')
 *     .with('cas-support', 'https://support.acme.com');
 * ```
 */
export class ServiceCatalog {
    /** A catalog with no configured endpoints. */
    static readonly empty = new ServiceCatalog(new Map());

    private readonly entries: ReadonlyMap<string, string>;

    private constructor(entries: ReadonlyMap<string, string>) {
        this.entries = entries;
    }

    /** Start building a catalog. */
    static create(): ServiceCatalog {
        return ServiceCatalog.empty;
    }

    /**
     * Return a new catalog with `serviceName` mapped to `endpoint`.
     * Pass `{ allowInsecureHttp: true }` only for trusted in-cluster HTTP endpoints.
     */
    with(
        serviceName: string,
        endpoint: string,
        options?: ValidateEndpointOptions,
    ): ServiceCatalog {
        const copy = new Map(this.entries);
        copy.set(serviceKey(serviceName), validateServiceEndpoint(endpoint, 'endpoint', options));
        return new ServiceCatalog(copy);
    }

    /** The configured endpoint for `serviceName`, or `undefined`. */
    tryGetEndpoint(serviceName: string): string | undefined {
        return this.entries.get(serviceKey(serviceName));
    }

    /** The configured endpoint for `serviceName`; throws when none is configured. */
    get(serviceName: string): string {
        const endpoint = this.tryGetEndpoint(serviceName);
        if (endpoint === undefined) {
            throw new Error(`No endpoint is configured for service '${serviceName}'.`);
        }
        return endpoint;
    }
}

/** Options for {@link OneNexusSdk}. Every field is optional. */
export interface OneNexusSdkOptions {
    /**
     * Fetch implementation for service calls and OIDC token requests. Defaults
     * to the global `fetch`, looked up per call. A caller-supplied fetch stays
     * caller-owned; the SDK never closes it.
     */
    readonly fetch?: PlatformFetch;
    /** Service-name to endpoint overrides used when a client omits `baseUrl`. */
    readonly endpoints?: ServiceCatalog;
    /** Shared server-adjusted clock and refresh leeway. Defaults to a `SystemClock` and 30 s. */
    readonly context?: ClientContext;
    /** Retries after the first attempt. Defaults to `2`; `0` disables retries. */
    readonly maxRetries?: number;
    /** Longest retry wait in ms. A longer server `Retry-After` returns the response. Defaults to `5_000`. */
    readonly maxRetryDelayMs?: number;
    /**
     * Total time budget in ms for one logical call, covering credential
     * resolution (including OIDC), every attempt and every retry wait.
     * Defaults to `30_000`; `Infinity` disables the deadline.
     */
    readonly timeoutMs?: number;
    /**
     * Factories for extra Kiota middlewares run once per HTTP attempt, after
     * auth and routing. Invoked per client so chains never share `.next` links.
     */
    readonly middlewares?: readonly PlatformMiddlewareFactory[];
}

/**
 * Root object shared by every OneNexus client and credential in an
 * application: fetch, server clock, timeout and retry policy, and service
 * endpoints.
 *
 * Create one per application (or configuration) and pass it to clients and
 * credentials so OIDC token requests use the same fetch, clock and timeout as
 * service calls. It owns no sockets or timers, so there is nothing to dispose.
 *
 * @example
 * ```ts
 * const sdk = new OneNexusSdk({
 *     endpoints: ServiceCatalog.create().with('cas', 'https://auth.acme.com'),
 * });
 * const credentials = sdk.createPrivateKeyJwtCredentials({ clientId, signingKey, signingKeyId });
 * const cas = new CasClient({ sdk, credentials });
 * ```
 */
export class OneNexusSdk {
    readonly fetch: PlatformFetch;
    readonly endpoints: ServiceCatalog;
    readonly context: ClientContext;
    readonly maxRetries: number;
    readonly maxRetryDelayMs: number;
    readonly timeoutMs: number;
    readonly middlewares: readonly PlatformMiddlewareFactory[];

    constructor(options: OneNexusSdkOptions = {}) {
        const maxRetries = options.maxRetries ?? DEFAULT_MAX_RETRIES;
        const maxRetryDelayMs = options.maxRetryDelayMs ?? DEFAULT_MAX_RETRY_DELAY_MS;
        const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
        if (!Number.isInteger(maxRetries) || maxRetries < 0) {
            throw new RangeError('maxRetries must be a non-negative integer.');
        }
        if (!Number.isFinite(maxRetryDelayMs) || maxRetryDelayMs < 0) {
            throw new RangeError('maxRetryDelayMs must be a non-negative finite number.');
        }
        if (Number.isNaN(timeoutMs) || timeoutMs <= 0) {
            throw new RangeError('timeoutMs must be positive, or Infinity to disable it.');
        }

        this.fetch = options.fetch ?? ((url, init) => globalThis.fetch(url, init));
        this.endpoints = options.endpoints ?? ServiceCatalog.empty;
        this.context = options.context ?? {
            clock: new SystemClock(),
            refreshLeewayMs: DEFAULT_REFRESH_LEEWAY_MS,
        };
        this.maxRetries = maxRetries;
        this.maxRetryDelayMs = maxRetryDelayMs;
        this.timeoutMs = timeoutMs;
        this.middlewares = options.middlewares ?? [];
    }

    /**
     * Resolve a service endpoint, in order: `explicit`, the catalog entry for
     * `serviceName`, the catalog entry for `fallbackServiceName`,
     * `defaultEndpoint`. Throws when none applies.
     */
    resolveEndpoint(
        serviceName: string,
        options: {
            readonly explicit?: string | undefined;
            readonly fallbackServiceName?: string | undefined;
            readonly defaultEndpoint?: string | undefined;
            readonly allowInsecureHttp?: boolean | undefined;
        } = {},
    ): string {
        const validationOptions: ValidateEndpointOptions = {
            allowInsecureHttp: options.allowInsecureHttp,
        };
        if (options.explicit !== undefined) {
            return validateServiceEndpoint(options.explicit, 'baseUrl', validationOptions);
        }
        const configured =
            this.endpoints.tryGetEndpoint(serviceName) ??
            (options.fallbackServiceName === undefined
                ? undefined
                : this.endpoints.tryGetEndpoint(options.fallbackServiceName));
        if (configured !== undefined) return configured;
        if (options.defaultEndpoint !== undefined) {
            return validateServiceEndpoint(
                options.defaultEndpoint,
                'defaultEndpoint',
                validationOptions,
            );
        }
        throw new Error(`No endpoint is configured for service '${serviceName}'.`);
    }

    /** The OIDC issuer: `explicit`, else the `cas` catalog entry, else {@link DEFAULT_CAS_ENDPOINT}. */
    resolveIssuer(explicit?: string): string {
        if (explicit !== undefined) return validateEndpoint(explicit, 'issuer');
        return this.resolveEndpoint(CAS_SERVICE_NAME, { defaultEndpoint: DEFAULT_CAS_ENDPOINT });
    }

    /** Token-grant credentials whose refreshes use this SDK's fetch, clock and timeout. */
    createTokenGrantCredentials(
        config: Omit<TokenGrantCredentialsConfig, 'sdk'>,
    ): TokenGrantCredentials {
        return new TokenGrantCredentials({ ...config, sdk: this });
    }

    /** `private_key_jwt` client credentials whose OIDC calls use this SDK's fetch, clock and timeout. */
    createPrivateKeyJwtCredentials(
        config: Omit<PrivateKeyJwtCredentialsConfig, 'sdk'>,
    ): PrivateKeyJwtCredentials {
        return new PrivateKeyJwtCredentials({ ...config, sdk: this });
    }

    /** Workload-identity credentials backed by a custom subject-token provider and this SDK's fetch, clock and timeout. */
    createWorkloadIdentityCredentials(
        config: Omit<WorkloadIdentityCredentialsConfig, 'sdk'>,
    ): WorkloadIdentityCredentials {
        return new WorkloadIdentityCredentials({ ...config, sdk: this });
    }
}

function serviceKey(serviceName: string): string {
    if (serviceName.trim().length === 0) {
        throw new TypeError('serviceName must not be empty.');
    }
    return serviceName.toLowerCase();
}

function validateServiceEndpoint(
    value: string,
    name: string,
    options?: ValidateEndpointOptions,
): string {
    validateEndpoint(value, name, options);
    if (new URL(value).search !== '') {
        throw new TypeError(`${name} must not include a query.`);
    }
    return value;
}
