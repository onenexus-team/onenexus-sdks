import {
    type Configuration,
    None,
    refreshTokenGrant,
    type ServerMetadata,
} from 'openid-client';

import { abortReason, deadlineSignal } from '../internal.js';
import { OneNexusSdk } from '../sdk.js';
import type { AccessToken, ClientContext, Credentials } from './credentials.js';
import { AuthenticationError, StaleCredentialsError } from './credentials.js';
import {
    buildOidcConfiguration,
    type GrantMetadata,
    isUnauthorizedError,
    oidcFetch,
    type OidcTokenGrant,
    RetryableLazy,
    runTokenGrant,
    toTokenGrant,
    TokenCache,
} from './internal/oidc-bridge.js';

/**
 * Configuration for {@link TokenGrantCredentials}.
 *
 * `token` is the access token used for API calls. Refresh token, ID token, and
 * scopes are grant metadata owned by this credential. If `refreshToken` and
 * `clientId` are supplied, this credential refreshes transparently near expiry,
 * using `serverMetadata`, else discovery on `issuer`, else the SDK's CAS issuer.
 */
export interface TokenGrantCredentialsConfig {
    readonly token: AccessToken;
    readonly refreshToken?: string;
    readonly idToken?: string;
    readonly scopes?: readonly string[];
    readonly issuer?: string;
    readonly clientId?: string;
    readonly serverMetadata?: ServerMetadata;
    /** Overrides the client context's refresh leeway for this credential. */
    readonly refreshLeewayMs?: number;
    /** SDK whose fetch, timeout and endpoints refreshes use. Defaults to a new `OneNexusSdk()`. */
    readonly sdk?: OneNexusSdk;
}

/**
 * Credentials backed by an externally obtained token grant.
 */
export class TokenGrantCredentials implements Credentials {
    private readonly cache: TokenCache;
    private metadata: GrantMetadata;
    private readonly config: TokenGrantCredentialsConfig;
    private readonly sdk: OneNexusSdk;
    private readonly configuration = new RetryableLazy<Configuration>();

    constructor(config: TokenGrantCredentialsConfig) {
        this.config = config;
        this.sdk = config.sdk ?? new OneNexusSdk();
        this.cache = new TokenCache(config.token, () => this.canRefresh());
        this.metadata = {
            refreshToken: config.refreshToken,
            idToken: config.idToken,
            scopes: config.scopes ?? [],
        };
    }

    get idToken(): string | undefined {
        return this.metadata.idToken;
    }

    get scopes(): readonly string[] {
        return this.metadata.scopes;
    }

    resolve(context: ClientContext, signal?: AbortSignal): Promise<AccessToken> {
        const leewayMs = this.config.refreshLeewayMs ?? context.refreshLeewayMs;
        if (this.cache.fresh(context, leewayMs) === undefined && !this.canRefresh()) {
            return Promise.reject(
                new StaleCredentialsError(
                    'TokenGrantCredentials: access token is stale and no refresh-token grant is configured.',
                ),
            );
        }
        return this.cache.resolve(context, leewayMs, signal, () => this.refresh(context));
    }

    /**
     * Stop using `token` if it is the held access token, was obtained at least
     * 10 seconds ago and a refresh-token grant is configured. The refresh token
     * is kept. See {@link Credentials.invalidate}.
     */
    invalidate(token: AccessToken): void {
        this.cache.invalidate(token);
    }

    snapshot(): Omit<TokenGrantCredentialsConfig, 'sdk'> {
        const { refreshToken, idToken, scopes } = this.metadata;
        return {
            token: this.cache.token ?? this.config.token,
            ...(refreshToken !== undefined && { refreshToken }),
            ...(idToken !== undefined && { idToken }),
            scopes,
            ...(this.config.issuer !== undefined && { issuer: this.config.issuer }),
            ...(this.config.clientId !== undefined && { clientId: this.config.clientId }),
            ...(this.config.serverMetadata !== undefined && {
                serverMetadata: this.config.serverMetadata,
            }),
            ...(this.config.refreshLeewayMs !== undefined && {
                refreshLeewayMs: this.config.refreshLeewayMs,
            }),
        };
    }

    private canRefresh(): boolean {
        return this.metadata.refreshToken !== undefined && this.config.clientId !== undefined;
    }

    private async refresh(context: ClientContext): Promise<OidcTokenGrant> {
        const { refreshToken } = this.metadata;
        const clientId = this.config.clientId;
        if (refreshToken === undefined || clientId === undefined) {
            throw new StaleCredentialsError('TokenGrantCredentials: missing refresh token.');
        }

        const deadline = deadlineSignal(this.sdk.timeoutMs);
        const fetch = oidcFetch(this.sdk.fetch, context.clock, deadline);
        try {
            const configuration = await this.configuration.get(() =>
                buildOidcConfiguration({
                    serverMetadata: this.config.serverMetadata,
                    resolveIssuer: () => this.sdk.resolveIssuer(this.config.issuer),
                    clientId,
                    clientAuth: None(),
                    timeoutMs: this.sdk.timeoutMs,
                    fetch,
                }),
            );
            const response = await runTokenGrant(configuration, fetch, () =>
                refreshTokenGrant(configuration, refreshToken),
            );
            const grant = toTokenGrant(response, context.clock, this.metadata);
            this.metadata = {
                refreshToken: grant.refreshToken,
                idToken: grant.idToken,
                scopes: grant.scopes,
            };
            return grant;
        } catch (error) {
            if (deadline?.aborted) throw abortReason(deadline);
            if (isUnauthorizedError(error)) {
                throw new AuthenticationError('TokenGrantCredentials: refresh token was rejected.', {
                    cause: error,
                });
            }
            throw error;
        }
    }
}
