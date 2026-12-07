/**
 * Internal helpers shared by the active credential implementations
 * (`TokenGrantCredentials`, `PrivateKeyJwtCredentials`,
 * `WorkloadIdentityFileCredentials`).
 *
 * Not part of the public API.
 */

import {
    allowInsecureRequests,
    type ClientAuth,
    Configuration,
    customFetch,
    type CustomFetchOptions,
    discovery,
    type ServerMetadata,
} from 'openid-client';

import type { PlatformFetch } from '../../http/options.js';
import {
    abortReason,
    combineSignals,
    observeServerDate,
    raceAbort,
    raceAbortResponse,
    validateEndpoint,
} from '../../internal.js';
import type { AccessToken, ClientContext, Clock } from '../credentials.js';

/** Fallback lifetime when the server omits `expires_in` (RFC 6749 §5.1 leaves it optional). */
const DEFAULT_LIFETIME_SECONDS = 3_600;

/** Optional token-response fields that callers may clear via explicit JSON `null`. */
const CLEARABLE_NULL_FIELDS = ['refresh_token', 'id_token', 'scope'] as const;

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
        const response = await raceAbortResponse(
            fetch(url, { ...(init as RequestInit), ...(signal && { signal }) }),
            signal,
        );
        observeServerDate(clock, response);
        return response;
    };
}

/**
 * Execute an `openid-client` token grant while capturing the original JSON
 * payload so {@link toTokenGrant} validates the server's raw values.
 *
 * `openid-client` rejects explicit `null` for optional fields like
 * `refresh_token`, requires `token_type` to be present, and silently coerces
 * string `expires_in` values into numbers. Adjusting only clearable `null`
 * fields and an omitted `token_type` on the cloned response handed to
 * `openid-client` keeps its HTTP/OAuth protocol checks intact while allowing
 * `toTokenGrant` to enforce one consistent contract across all credential flows.
 */
export async function runTokenGrant(
    configuration: Configuration,
    baseFetch: ReturnType<typeof oidcFetch>,
    execute: () => Promise<object>,
): Promise<object> {
    let rawBody: object | undefined;
    configuration[customFetch] = async (url, init) => {
        const response = await baseFetch(url, init);
        if (!response.ok) return response;

        const text = await response.text();
        let parsed: unknown;
        try {
            parsed = JSON.parse(text);
        } catch {
            return cloneResponse(response, text);
        }
        if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
            return cloneResponse(response, text);
        }

        rawBody = parsed;
        const record = parsed as Record<string, unknown>;
        const hasClearableNull = CLEARABLE_NULL_FIELDS.some(
            (field) => Object.hasOwn(record, field) && record[field] === null,
        );
        const missingTokenType = !Object.hasOwn(record, 'token_type');
        if (!hasClearableNull && !missingTokenType) {
            return cloneResponse(response, text);
        }

        const sanitized: Record<string, unknown> = { ...record };
        for (const field of CLEARABLE_NULL_FIELDS) {
            if (sanitized[field] === null) delete sanitized[field];
        }
        if (missingTokenType) {
            sanitized['token_type'] = 'Bearer';
        }
        const headers = new Headers(response.headers);
        headers.delete('content-length');
        return new Response(JSON.stringify(sanitized), {
            status: response.status,
            statusText: response.statusText,
            headers,
        });
    };

    const validated = await execute();
    return rawBody ?? validated;
}

function cloneResponse(response: Response, bodyText: string): Response {
    return new Response(bodyText, {
        status: response.status,
        statusText: response.statusText,
        headers: response.headers,
    });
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
        const issuerUrl = new URL(validateEndpoint(options.serverMetadata.issuer, 'issuer'));
        const tokenEndpoint = options.serverMetadata.token_endpoint;
        const tokenUrl =
            tokenEndpoint !== undefined
                ? new URL(validateEndpoint(tokenEndpoint, 'token_endpoint'))
                : undefined;
        const configuration = new Configuration(
            options.serverMetadata,
            options.clientId,
            undefined,
            options.clientAuth,
        );
        if (issuerUrl.protocol === 'http:' || tokenUrl?.protocol === 'http:') {
            allowInsecureRequests(configuration);
        }
        if (timeout !== undefined) configuration.timeout = timeout;
        return configuration;
    }

    const issuerUrl = new URL(options.resolveIssuer());
    const allowLoopbackHttp = issuerUrl.protocol === 'http:';
    const configuration = await discovery(
        issuerUrl,
        options.clientId,
        undefined,
        options.clientAuth,
        {
            [customFetch]: options.fetch,
            ...(timeout !== undefined && { timeout }),
            ...(allowLoopbackHttp && { execute: [allowInsecureRequests] }),
        },
    );
    const discoveredTokenEndpoint = configuration.serverMetadata().token_endpoint;
    if (typeof discoveredTokenEndpoint === 'string') {
        validateEndpoint(discoveredTokenEndpoint, 'token_endpoint');
    }
    return configuration;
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

/** The renewal window opens this long before expiry (clamped to half the token lifetime). */
const RENEWAL_WINDOW_MS = 5 * 60_000;

/**
 * Shortest gap between token requests the cache starts on its own: no renewal
 * within this long after a failed refresh, and no invalidation of a token
 * stored less than this long ago.
 */
const MIN_REFRESH_INTERVAL_MS = 10_000;

interface CachedToken {
    readonly token: AccessToken;
    readonly lifetimeMs?: number | undefined;
}

interface CacheEntry extends CachedToken {
    /** When the token was stored; absent for a token given at construction. */
    readonly stored?: Stamp;
    /** Set by {@link TokenCache.invalidate}; a rejected token is never returned again. */
    rejected?: boolean;
}

/** An instant together with the clock that measured it, so its age is read on that same clock. */
interface Stamp {
    readonly clock: Clock;
    readonly atMs: number;
}

function stamp(clock: Clock): Stamp {
    return { clock, atMs: clock.serverNow() };
}

/**
 * Whether `at` is less than {@link MIN_REFRESH_INTERVAL_MS} from now on its clock. A time that far
 * ahead of now (the server clock was corrected backwards) counts as long ago, so a correction cannot
 * stall renewals or invalidation until the clock catches up.
 */
function isRecent(at: Stamp): boolean {
    return Math.abs(at.clock.serverNow() - at.atMs) < MIN_REFRESH_INTERVAL_MS;
}

/** `windowMs`, clamped to half the token lifetime when it is known. */
function clampToLifetime(windowMs: number, lifetimeMs: number | undefined): number {
    return lifetimeMs === undefined ? windowMs : Math.min(windowMs, lifetimeMs / 2);
}

/**
 * Cached access token plus single-flight refresh, shared by every built-in
 * credential. See "Renewal and rejected tokens" in the repository `README.md`.
 */
export class TokenCache {
    private cached: CacheEntry | undefined;
    private inFlight: Promise<AccessToken> | undefined;
    private failed: Stamp | undefined;
    private readonly canRefresh: () => boolean;

    /**
     * @param initial Token to start with; it counts as old for {@link invalidate}.
     * @param canRefresh Whether the credential can get another token right now.
     */
    constructor(initial?: AccessToken, canRefresh: () => boolean = () => true) {
        if (initial !== undefined) this.cached = { token: initial };
        this.canRefresh = canRefresh;
    }

    /** The stored token, even when it is stale or rejected. */
    get token(): AccessToken | undefined {
        return this.cached?.token;
    }

    /**
     * The cached token if it is usable: not rejected and outside the refresh
     * leeway (`min(leewayMs, lifetime / 2)`).
     */
    fresh(context: ClientContext, leewayMs: number): AccessToken | undefined {
        if (this.cached === undefined || this.cached.rejected === true) return undefined;
        const { token, lifetimeMs } = this.cached;
        const remainingMs = token.expiresAt.getTime() - context.clock.serverNow();
        return remainingMs > clampToLifetime(leewayMs, lifetimeMs) ? token : undefined;
    }

    /**
     * A usable token is returned at once; inside the renewal window this also
     * starts a refresh the caller does not wait for. Without a usable token,
     * every caller waits for one shared refresh.
     */
    resolve(
        context: ClientContext,
        leewayMs: number,
        signal: AbortSignal | undefined,
        refresh: () => Promise<CachedToken>,
    ): Promise<AccessToken> {
        if (signal?.aborted) return Promise.reject(abortReason(signal));
        const usable = this.fresh(context, leewayMs);
        if (usable === undefined) {
            return raceAbort(this.inFlight ?? this.startRefresh(context, refresh), signal);
        }
        if (this.inFlight === undefined && this.renewalDue(context) && this.canRefresh()) {
            void this.startRefresh(context, refresh);
        }
        return Promise.resolve(usable);
    }

    /**
     * Stop using `token` if it is the cached one, was stored at least
     * {@link MIN_REFRESH_INTERVAL_MS} ago and the credential can refresh.
     * Never throws, blocks, or starts a refresh.
     */
    invalidate(token: AccessToken): void {
        const entry = this.cached;
        if (entry === undefined || entry.token.accessToken !== token.accessToken) return;
        const { stored } = entry;
        if (stored !== undefined && isRecent(stored)) return;
        if (this.canRefresh()) entry.rejected = true;
    }

    /** Whether the cached token is inside the renewal window and no refresh failed recently. */
    private renewalDue(context: ClientContext): boolean {
        if (this.cached === undefined) return false;
        const { token, lifetimeMs } = this.cached;
        const nowMs = context.clock.serverNow();
        return (
            token.expiresAt.getTime() - nowMs <= clampToLifetime(RENEWAL_WINDOW_MS, lifetimeMs) &&
            (this.failed === undefined || !isRecent(this.failed))
        );
    }

    private startRefresh(
        context: ClientContext,
        refresh: () => Promise<CachedToken>,
    ): Promise<AccessToken> {
        const started: Promise<AccessToken> = Promise.resolve()
            .then(refresh)
            .then(
                (result) => {
                    this.cached = {
                        token: result.token,
                        lifetimeMs: result.lifetimeMs,
                        stored: stamp(context.clock),
                    };
                    this.failed = undefined;
                    if (this.inFlight === started) this.inFlight = undefined;
                    return result.token;
                },
                (error: unknown) => {
                    this.failed = stamp(context.clock);
                    if (this.inFlight === started) this.inFlight = undefined;
                    throw error;
                },
            );
        started.catch(() => {});
        this.inFlight = started;
        return started;
    }
}
