/**
 * Internal helpers shared by the active credential implementations
 * (`TokenGrantCredentials`, `PrivateKeyJwtCredentials`,
 * `WorkloadIdentityFileCredentials`).
 *
 * Not part of the public API.
 */

import {
    type ClientAuth,
    Configuration,
    customFetch,
    type CustomFetchOptions,
    discovery,
    type ServerMetadata,
} from 'openid-client';

import type { PlatformFetch } from '../../http/options.js';
import { abortReason, combineSignals, observeServerDate, raceAbort } from '../../internal.js';
import type { AccessToken, ClientContext, Clock } from '../credentials.js';

/** Fallback lifetime when the server omits `expires_in` (RFC 6749 §5.1 leaves it optional). */
const DEFAULT_LIFETIME_SECONDS = 3_600;

/** OAuth error codes meaning the credential itself was rejected; retrying cannot help. */
const REJECTED_GRANT_ERRORS: ReadonlySet<string> = new Set([
    'invalid_grant',
    'invalid_client',
    'unauthorized_client',
    'invalid_scope',
    'unsupported_grant_type',
]);

/** Grant metadata carried between refreshes. */
export interface GrantMetadata {
    readonly refreshToken?: string | undefined;
    readonly idToken?: string | undefined;
    readonly scopes: readonly string[];
}

/**
 * Token-endpoint response converted into the SDK's domain shape.
 */
export interface OidcTokenGrant extends GrantMetadata {
    readonly token: AccessToken;
    readonly lifetimeMs: number;
}

/**
 * Validate a token-endpoint JSON body and convert it into an {@link OidcTokenGrant}.
 *
 * Field names are matched exactly (RFC 6749 names are case-sensitive):
 * - `access_token` must be a non-empty string.
 * - `token_type` must be `Bearer` (any case); omitted means `Bearer`.
 * - `expires_in` must be a finite positive number; omitted means one hour.
 * - `refresh_token`, `id_token`, `scope`: omitted keeps `prior`; explicit `null` clears.
 */
export function toTokenGrant(response: object, clock: Clock, prior?: GrantMetadata): OidcTokenGrant {
    const body = response as Readonly<Record<string, unknown>>;

    const accessToken = Object.hasOwn(body, 'access_token') ? body['access_token'] : undefined;
    if (typeof accessToken !== 'string' || accessToken.trim().length === 0) {
        throw invalidField('access_token');
    }
    if (Object.hasOwn(body, 'token_type')) {
        const tokenType = body['token_type'];
        if (typeof tokenType !== 'string' || tokenType.toLowerCase() !== 'bearer') {
            throw invalidField('token_type');
        }
    }

    let lifetimeSeconds = DEFAULT_LIFETIME_SECONDS;
    if (Object.hasOwn(body, 'expires_in')) {
        const expiresIn = body['expires_in'];
        if (typeof expiresIn !== 'number' || !Number.isFinite(expiresIn) || expiresIn <= 0) {
            throw invalidField('expires_in');
        }
        lifetimeSeconds = expiresIn;
    }
    const lifetimeMs = lifetimeSeconds * 1_000;
    const expiresAt = new Date(clock.serverNow() + lifetimeMs);
    if (Number.isNaN(expiresAt.getTime())) throw invalidField('expires_in');

    return {
        token: { accessToken, tokenType: 'Bearer', expiresAt },
        lifetimeMs,
        refreshToken: optionalString(body, 'refresh_token', prior?.refreshToken),
        idToken: optionalString(body, 'id_token', prior?.idToken),
        scopes: scopesOf(body, prior?.scopes ?? []),
    };
}

function optionalString(
    body: Readonly<Record<string, unknown>>,
    name: string,
    prior: string | undefined,
): string | undefined {
    if (!Object.hasOwn(body, name)) return prior;
    const value = body[name];
    if (value === null) return undefined;
    if (typeof value !== 'string') throw invalidField(name);
    return value;
}

function scopesOf(
    body: Readonly<Record<string, unknown>>,
    prior: readonly string[],
): readonly string[] {
    if (!Object.hasOwn(body, 'scope')) return prior;
    const value = body['scope'];
    if (value === null) return [];
    if (typeof value !== 'string') throw invalidField('scope');
    return value.split(' ').filter((scope) => scope.length > 0);
}

function invalidField(name: string): Error {
    return new Error(`The token endpoint returned an invalid "${name}".`);
}

/**
 * Whether an error means the auth server rejected the credential itself: HTTP
 * `401`/`403`, or an OAuth error such as `invalid_grant` / `invalid_client`.
 */
export function isUnauthorizedError(error: unknown, depth = 0): boolean {
    if (error === null || typeof error !== 'object' || depth > 8) return false;

    const candidate = error as {
        readonly status?: unknown;
        readonly statusCode?: unknown;
        readonly response?: { readonly status?: unknown };
        readonly error?: unknown;
        readonly cause?: unknown;
    };
    const status = candidate.status ?? candidate.statusCode ?? candidate.response?.status;
    return (
        status === 401 ||
        status === 403 ||
        (typeof candidate.error === 'string' &&
            REJECTED_GRANT_ERRORS.has(candidate.error.toLowerCase())) ||
        isUnauthorizedError(candidate.cause, depth + 1)
    );
}

/**
 * Fetch used for OIDC calls during one refresh: bounded by the refresh
 * `deadline`, and recording every response's `Date` header (rejections included).
 */
export function oidcFetch(
    fetch: PlatformFetch,
    clock: Clock,
    deadline: AbortSignal | undefined,
): (url: string, init: CustomFetchOptions) => Promise<Response> {
    return async (url, init) => {
        const signal = combineSignals(init.signal, deadline);
        const response = await fetch(url, { ...(init as RequestInit), ...(signal && { signal }) });
        observeServerDate(clock, response);
        return response;
    };
}

/** Build an `openid-client` Configuration from pre-resolved metadata or OIDC discovery. */
export async function buildOidcConfiguration(options: {
    readonly serverMetadata?: ServerMetadata | undefined;
    readonly resolveIssuer: () => string;
    readonly clientId: string;
    readonly clientAuth: ClientAuth;
    readonly timeoutMs: number;
    readonly fetch: ReturnType<typeof oidcFetch>;
}): Promise<Configuration> {
    const timeout = Number.isFinite(options.timeoutMs)
        ? Math.max(1, Math.ceil(options.timeoutMs / 1_000))
        : undefined;
    if (options.serverMetadata) {
        const configuration = new Configuration(
            options.serverMetadata,
            options.clientId,
            undefined,
            options.clientAuth,
        );
        if (timeout !== undefined) configuration.timeout = timeout;
        return configuration;
    }
    return discovery(
        new URL(options.resolveIssuer()),
        options.clientId,
        undefined,
        options.clientAuth,
        { [customFetch]: options.fetch, ...(timeout !== undefined && { timeout }) },
    );
}

/**
 * A lazily started promise that is forgotten when it rejects, so a failed
 * discovery is retried on the next call instead of being cached forever.
 */
export class RetryableLazy<T> {
    private promise: Promise<T> | undefined;

    get(start: () => Promise<T>): Promise<T> {
        if (this.promise === undefined) {
            const started = start();
            this.promise = started;
            started.catch(() => {
                if (this.promise === started) this.promise = undefined;
            });
        }
        return this.promise;
    }
}

interface CachedToken {
    readonly token: AccessToken;
    readonly lifetimeMs?: number | undefined;
}

/**
 * Cached access token plus single-flight refresh, shared by every built-in
 * credential.
 */
export class TokenCache {
    private cached: CachedToken | undefined;
    private inFlight: Promise<AccessToken> | undefined;

    constructor(initial?: AccessToken) {
        if (initial !== undefined) this.cached = { token: initial };
    }

    get token(): AccessToken | undefined {
        return this.cached?.token;
    }

    /**
     * The cached token if it is outside the refresh window (`min(leewayMs, lifetime / 2)`).
     */
    fresh(context: ClientContext, leewayMs: number): AccessToken | undefined {
        if (this.cached === undefined) return undefined;
        const { token, lifetimeMs } = this.cached;
        const leeway = lifetimeMs === undefined ? leewayMs : Math.min(leewayMs, lifetimeMs / 2);
        return token.expiresAt.getTime() - context.clock.serverNow() > leeway ? token : undefined;
    }

    resolve(
        context: ClientContext,
        leewayMs: number,
        signal: AbortSignal | undefined,
        refresh: () => Promise<CachedToken>,
    ): Promise<AccessToken> {
        if (signal?.aborted) return Promise.reject(abortReason(signal));
        const fresh = this.fresh(context, leewayMs);
        if (fresh !== undefined) return Promise.resolve(fresh);

        if (this.inFlight === undefined) {
            const started: Promise<AccessToken> = Promise.resolve()
                .then(refresh)
                .then(
                    (result) => {
                        this.cached = result;
                        if (this.inFlight === started) this.inFlight = undefined;
                        return result.token;
                    },
                    (error: unknown) => {
                        if (this.inFlight === started) this.inFlight = undefined;
                        throw error;
                    },
                );
            started.catch(() => {});
            this.inFlight = started;
        }
        return raceAbort(this.inFlight, signal);
    }
}
