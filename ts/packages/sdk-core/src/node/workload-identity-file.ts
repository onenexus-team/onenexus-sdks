import { readFile } from 'node:fs/promises';

import type { ServerMetadata } from 'openid-client';

import type { AccessToken, ClientContext, Credentials } from '../credentials/credentials.js';
import { AuthenticationError } from '../credentials/credentials.js';
import {
    isUnauthorizedError,
    oidcFetch,
    type OidcTokenGrant,
    RetryableLazy,
    toTokenGrant,
    TokenCache,
} from '../credentials/internal/oidc-bridge.js';
import {
    abortReason,
    deadlineSignal,
    discardBody,
    getResponseSignal,
    isAbortError,
} from '../internal.js';
import { OneNexusSdk, validateEndpoint } from '../sdk.js';

/**
 * The custom OAuth grant type CAS recognises for the workload-identity file
 * exchange. The workload presents the file token as `subject_token` with
 * {@link WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE}, and CAS mints a CAS access token in
 * return.
 *
 * It is a custom grant (not RFC 8693 token-exchange) because the presented
 * token is an *external* identity token, not a CAS-issued `subject_token`.
 */
export const WORKLOAD_IDENTITY_GRANT_TYPE =
    'urn:onenexus:params:oauth:grant-type:workload-identity';

/** Custom `subject_token_type` value for workload-identity file tokens. */
export const WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE = 'urn:ietf:params:oauth:token-type:jwt';

/**
 * Neutral default mount path for the workload-identity token. Platform deployments
 * project their runtime identity token to this path; on Kubernetes that is a
 * projected ServiceAccount token volume mounted here.
 */
export const DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH = '/var/run/secrets/onenexus/token';

/**
 * Configuration for {@link WorkloadIdentityFileCredentials}.
 *
 * Runtime-agnostic by design: the credential knows only about *a file that
 * contains a token*. A workload running inside the OneNexus platform points
 * `tokenPath` at whatever file its runtime mounts (on Kubernetes that is the
 * projected ServiceAccount token), and CAS exchanges that token for a CAS
 * access token.
 */
export interface WorkloadIdentityFileCredentialsConfig {
    /** OIDC issuer. Defaults to the SDK's `cas` endpoint, else `https://auth.onenexus.cloud`. */
    readonly issuer?: string;
    /**
     * Path to the runtime-mounted identity token. Defaults to
     * {@link DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH}. Override in tests or for
     * non-standard projections.
     */
    readonly tokenPath?: string;
    /**
     * Optional OAuth `client_id` compatibility override. By default this
     * credential sends no `client_id`; the workload identity is the file token.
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
 * Exchange a file-mounted identity token for a CAS access token.
 *
 * On each refresh, reads the token from `tokenPath` on disk and presents it to
 * CAS under the {@link WORKLOAD_IDENTITY_GRANT_TYPE} grant. Caches the resulting CAS
 * access token until shortly before expiry; concurrent `resolve()` calls during
 * a refresh share one in-flight request (single-flight).
 *
 * **Node-only.** Lives under the `@onenexus-team/sdk-core/node` subpath because the
 * token mount is a Node filesystem read. Browser bundles cannot include this;
 * importing this subpath in a browser build errors on `node:fs/promises`.
 *
 * Refresh re-reads the token from disk on every call — the runtime rotates the
 * projection in place, so caching the file token in memory would risk using a
 * stale one. Caching the CAS access token (the exchange result) is what
 * amortises the cost across many `resolve()` calls.
 */
export class WorkloadIdentityFileCredentials implements Credentials {
    private readonly config: WorkloadIdentityFileCredentialsConfig;
    private readonly sdk: OneNexusSdk;
    private readonly cache = new TokenCache();
    private readonly tokenEndpoint = new RetryableLazy<string>();

    constructor(config: WorkloadIdentityFileCredentialsConfig = {}) {
        this.config = config;
        this.sdk = config.sdk ?? new OneNexusSdk();
    }

    resolve(context: ClientContext, signal?: AbortSignal): Promise<AccessToken> {
        return this.cache.resolve(context, context.refreshLeewayMs, signal, () =>
            this.refresh(context),
        );
    }

    private async discoverTokenEndpoint(fetch: ReturnType<typeof oidcFetch>): Promise<string> {
        let metadata: Partial<ServerMetadata> | undefined = this.config.serverMetadata;
        if (metadata === undefined) {
            const issuer = this.sdk.resolveIssuer(this.config.issuer);
            const response = await fetch(
                `${issuer.replace(/\/$/, '')}/.well-known/openid-configuration`,
                { method: 'GET', headers: { Accept: 'application/json' }, redirect: 'manual', body: undefined },
            );
            if (!response.ok) {
                discardBody(response);
                throw Object.assign(new Error('Workload identity OIDC discovery failed.'), {
                    response: { status: response.status },
                });
            }
            metadata = (await response.json()) as Partial<ServerMetadata>;
            if (typeof metadata.issuer !== 'string' || !sameUrl(metadata.issuer, issuer)) {
                throw new Error('Workload identity OIDC discovery issuer does not match the configured issuer.');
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
        const tokenPath = this.config.tokenPath ?? DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH;
        // Read on every refresh — the runtime rotates the projection in place.
        const identityToken = (
            await readFile(tokenPath, {
                encoding: 'utf-8',
                ...(deadline !== undefined && { signal: deadline }),
            })
        ).trim();
        if (identityToken.length === 0) {
            throw new Error(`Workload identity token file '${tokenPath}' is empty.`);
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

        const fetch = oidcFetch(this.sdk.fetch, context.clock, deadline);
        try {
            const tokenEndpoint = await this.tokenEndpoint.get(() =>
                this.discoverTokenEndpoint(fetch),
            );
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
                    'WorkloadIdentityFileCredentials: the workload identity token was rejected.',
                    { cause: error },
                );
            }
            throw error;
        }
    }
}

/** The OAuth `error` code of a JSON error body, if any; otherwise discards the body. */
async function readOAuthError(response: Response): Promise<string | undefined> {
    const signal = getResponseSignal(response);
    if (signal?.aborted) throw abortReason(signal);
    const contentType = response.headers.get('content-type')?.toLowerCase() ?? '';
    if (!contentType.includes('json')) {
        discardBody(response);
        return undefined;
    }
    try {
        const body: unknown = await response.json();
        const error = (body as { readonly error?: unknown } | null)?.error;
        return typeof error === 'string' ? error : undefined;
    } catch (error) {
        if (signal?.aborted) throw abortReason(signal);
        if (isAbortError(error)) throw error;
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
