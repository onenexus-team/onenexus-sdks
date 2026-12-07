import type { ServerMetadata } from 'openid-client';

import {
    abortReason,
    deadlineSignal,
    discardBody,
    getResponseSignal,
    isResponseAbortError,
    raceAbort,
    validateEndpoint,
} from '../internal.js';
import { OneNexusSdk } from '../sdk.js';
import type { AccessToken, ClientContext, Credentials } from './credentials.js';
import { AuthenticationError } from './credentials.js';
import {
    isUnauthorizedError,
    oidcFetch,
    type OidcTokenGrant,
    RetryableLazy,
    toTokenGrant,
    TokenCache,
} from './internal/oidc-bridge.js';

/**
 * The custom OAuth grant type CAS recognises for the workload-identity
 * exchange. The workload presents an external identity token as `subject_token`
 * with {@link WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE}, and CAS mints a CAS access
 * token in return.
 *
 * It is a custom grant (not RFC 8693 token-exchange) because the presented
 * token is an *external* identity token, not a CAS-issued `subject_token`.
 */
export const WORKLOAD_IDENTITY_GRANT_TYPE =
    'urn:onenexus:params:oauth:grant-type:workload-identity';

/** Standard RFC 8693 `subject_token_type` value for JWT workload-identity tokens. */
export const WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE = 'urn:ietf:params:oauth:token-type:jwt';

/** Context passed to a {@link SubjectTokenProvider} on each refresh. */
export interface SubjectTokenRequest {
    /**
     * Deadline signal for the shared refresh (`sdk.timeoutMs`), or `undefined`
     * when `sdk.timeoutMs` is `Infinity`. This reflects the refresh budget
     * rather than an individual caller's cancellation signal.
     */
    readonly signal?: AbortSignal;
}

/** Callback returning a fresh workload subject token on every refresh. */
export type SubjectTokenProvider = (request: SubjectTokenRequest) => string | Promise<string>;

/** Configuration for {@link WorkloadIdentityCredentials}. */
export interface WorkloadIdentityCredentialsConfig {
    /** Supplies a fresh workload subject token (for example, a SPIRE JWT-SVID) on each refresh. */
    readonly subjectTokenProvider: SubjectTokenProvider;
    /** OIDC issuer. Defaults to the SDK's `cas` endpoint, else `https://auth.onenexus.cloud`. */
    readonly issuer?: string;
    /**
     * Optional OAuth `client_id` compatibility override. By default this
     * credential sends no `client_id`; the workload identity is the subject token.
     */
    readonly clientId?: string;
    readonly audience?: string;
    readonly scopes?: readonly string[];
    /** Pre-resolved server metadata. When supplied, skips OIDC discovery. */
    readonly serverMetadata?: ServerMetadata;
    /** SDK whose fetch, timeout and endpoints OIDC calls use. Defaults to a new `OneNexusSdk()`. */
    readonly sdk?: OneNexusSdk;
}

/**
 * Exchange a dynamically supplied workload identity token for a CAS access token.
 *
 * Invokes `subjectTokenProvider` on every refresh so rotated runtime identities
 * are picked up automatically, and caches the resulting CAS access token with
 * single-flight refresh. Runtime-agnostic (no Node filesystem dependency).
 */
export class WorkloadIdentityCredentials implements Credentials {
    private readonly config: WorkloadIdentityCredentialsConfig;
    private readonly sdk: OneNexusSdk;
    private readonly resolvedIssuer: string | undefined;
    private readonly cache = new TokenCache();
    private readonly tokenEndpoint = new RetryableLazy<string>();

    constructor(config: WorkloadIdentityCredentialsConfig) {
        if (typeof config.subjectTokenProvider !== 'function') {
            throw new TypeError('subjectTokenProvider must be a function.');
        }
        this.config = config;
        this.sdk = config.sdk ?? new OneNexusSdk();
        if (config.serverMetadata === undefined) {
            this.resolvedIssuer = this.sdk.resolveIssuer(config.issuer);
        }
    }

    resolve(context: ClientContext, signal?: AbortSignal): Promise<AccessToken> {
        return this.cache.resolve(context, context.refreshLeewayMs, signal, () =>
            this.refresh(context),
        );
    }

    /**
     * Stop using `token` if it is the cached one and was obtained at least 10
     * seconds ago. See {@link Credentials.invalidate}.
     */
    invalidate(token: AccessToken): void {
        this.cache.invalidate(token);
    }

    private async discoverTokenEndpoint(fetch: ReturnType<typeof oidcFetch>): Promise<string> {
        let metadata: Partial<ServerMetadata> | undefined = this.config.serverMetadata;
        if (metadata === undefined) {
            const issuer = this.resolvedIssuer ?? this.sdk.resolveIssuer(this.config.issuer);
            const response = await fetch(
                `${issuer.replace(/\/$/, '')}/.well-known/openid-configuration`,
                {
                    method: 'GET',
                    headers: { Accept: 'application/json' },
                    redirect: 'manual',
                    body: undefined,
                },
            );
            if (!response.ok) {
                discardBody(response);
                throw new Error(
                    `Workload identity OIDC discovery failed with HTTP ${String(response.status)}.`,
                );
            }
            const parsed: unknown = await response.json();
            if (parsed === null || typeof parsed !== 'object') {
                throw new Error('Workload identity OIDC discovery response is not a JSON object.');
            }
            metadata = parsed;
            if (typeof metadata.issuer !== 'string' || !sameUrl(metadata.issuer, issuer)) {
                throw new Error(
                    'Workload identity OIDC discovery issuer does not match the configured issuer.',
                );
            }
        }
        const tokenEndpoint = metadata.token_endpoint;
        if (typeof tokenEndpoint !== 'string') {
            throw new Error('Workload identity OIDC metadata is missing token_endpoint.');
        }
        return validateEndpoint(tokenEndpoint, 'token_endpoint');
    }

    private async refresh(context: ClientContext): Promise<OidcTokenGrant> {
        const deadline = deadlineSignal(this.sdk.timeoutMs);
        const fetch = oidcFetch(this.sdk.fetch, context.clock, deadline);
        const request: SubjectTokenRequest = deadline === undefined ? {} : { signal: deadline };

        try {
            const tokenEndpoint = await this.tokenEndpoint.get(() =>
                this.discoverTokenEndpoint(fetch),
            );
            const raw: unknown = await raceAbort(
                Promise.resolve().then(() => this.config.subjectTokenProvider(request)),
                deadline,
            );
            if (typeof raw !== 'string') {
                throw new TypeError(
                    'Workload identity subject token provider must return a string.',
                );
            }
            const identityToken = raw.trim();
            if (identityToken.length === 0) {
                throw new Error('Workload identity subject token provider returned an empty token.');
            }

            const parameters: Record<string, string> = {
                grant_type: WORKLOAD_IDENTITY_GRANT_TYPE,
                subject_token: identityToken,
                subject_token_type: WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE,
            };
            if (this.config.clientId !== undefined) parameters['client_id'] = this.config.clientId;
            if (this.config.audience !== undefined) parameters['audience'] = this.config.audience;
            if (this.config.scopes !== undefined && this.config.scopes.length > 0) {
                parameters['scope'] = this.config.scopes.join(' ');
            }

            const response = await fetch(tokenEndpoint, {
                method: 'POST',
                body: new URLSearchParams(parameters),
                headers: {
                    Accept: 'application/json',
                    'Content-Type': 'application/x-www-form-urlencoded',
                },
                redirect: 'manual',
            });
            if (!response.ok) {
                throw Object.assign(new Error('Workload identity token request failed.'), {
                    response: { status: response.status },
                    error: await readOAuthError(response),
                });
            }
            const payload: unknown = await response.json();
            if (payload === null || typeof payload !== 'object') {
                throw new Error('Workload identity token response is not a JSON object.');
            }
            return toTokenGrant(payload, context.clock);
        } catch (error) {
            if (deadline?.aborted) throw abortReason(deadline);
            if (isUnauthorizedError(error)) {
                throw new AuthenticationError(
                    'WorkloadIdentityCredentials: the workload identity token was rejected.',
                    { cause: error },
                );
            }
            throw error;
        }
    }
}

/** The OAuth `error` code of a JSON error body, if any; otherwise discards the body. */
async function readOAuthError(response: Response): Promise<string | undefined> {
    const contentType = response.headers.get('content-type')?.toLowerCase() ?? '';
    if (!contentType.includes('json')) {
        discardBody(response);
        return undefined;
    }
    const signal = getResponseSignal(response);
    try {
        const body: unknown = await response.json();
        const error = (body as { readonly error?: unknown } | null)?.error;
        return typeof error === 'string' ? error : undefined;
    } catch (error) {
        if (isResponseAbortError(error, signal)) throw error;
        return undefined;
    }
}

function sameUrl(left: string, right: string): boolean {
    try {
        return new URL(left).href === new URL(right).href;
    } catch {
        return false;
    }
}
