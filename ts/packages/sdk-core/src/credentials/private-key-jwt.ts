import {
    clientCredentialsGrant,
    type Configuration,
    modifyAssertion,
    PrivateKeyJwt,
    type ServerMetadata,
} from 'openid-client';

import { abortReason, deadlineSignal } from '../internal.js';
import { OneNexusSdk } from '../sdk.js';
import type { AccessToken, ClientContext, Clock, Credentials } from './credentials.js';
import { AuthenticationError } from './credentials.js';
import {
    buildOidcConfiguration,
    isUnauthorizedError,
    oidcFetch,
    type OidcTokenGrant,
    RetryableLazy,
    runTokenGrant,
    toTokenGrant,
    TokenCache,
} from './internal/oidc-bridge.js';

const CLIENT_ASSERTION_JWT_TYPE = 'client-authentication+jwt';
const CLIENT_ASSERTION_LIFETIME_SECONDS = 60;

/**
 * Configuration for the Client Credentials grant with `private_key_jwt` client
 * authentication.
 */
export interface PrivateKeyJwtCredentialsConfig {
    /** OIDC issuer. Defaults to the SDK's `cas` endpoint, else `https://auth.onenexus.cloud`. */
    readonly issuer?: string;
    readonly clientId: string;
    readonly audience?: string;
    readonly scopes?: readonly string[];
    /** Private key used to sign client assertions (Web Crypto `CryptoKey`). */
    readonly signingKey: CryptoKey;
    /** Key identifier, surfaced as the JWT `kid` header. */
    readonly signingKeyId: string;
    /** Pre-resolved server metadata. When supplied, skips OIDC discovery. */
    readonly serverMetadata?: ServerMetadata;
    /** SDK whose fetch, timeout and endpoints OIDC calls use. Defaults to a new `OneNexusSdk()`. */
    readonly sdk?: OneNexusSdk;
}

/**
 * Scenario 3.1b — Customer backend with a registered keypair.
 *
 * Signs short-lived client assertions for the Client Credentials grant and
 * caches the resulting access token until shortly before expiry (single-flight).
 * Assertion timestamps use the server-corrected clock.
 */
export class PrivateKeyJwtCredentials implements Credentials {
    private readonly config: PrivateKeyJwtCredentialsConfig;
    private readonly sdk: OneNexusSdk;
    private readonly cache = new TokenCache();
    private readonly configuration = new RetryableLazy<Configuration>();
    private assertionClock: Clock | undefined;

    constructor(config: PrivateKeyJwtCredentialsConfig) {
        this.config = config;
        this.sdk = config.sdk ?? new OneNexusSdk();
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

    private async refresh(context: ClientContext): Promise<OidcTokenGrant> {
        const deadline = deadlineSignal(this.sdk.timeoutMs);
        const fetch = oidcFetch(this.sdk.fetch, context.clock, deadline);
        const parameters: Record<string, string> = {};
        if (this.config.audience !== undefined) parameters['audience'] = this.config.audience;
        if (this.config.scopes !== undefined && this.config.scopes.length > 0) {
            parameters['scope'] = this.config.scopes.join(' ');
        }
        try {
            const configuration = await this.configuration.get(() =>
                buildOidcConfiguration({
                    serverMetadata: this.config.serverMetadata,
                    resolveIssuer: () => this.sdk.resolveIssuer(this.config.issuer),
                    clientId: this.config.clientId,
                    clientAuth: PrivateKeyJwt(
                        { key: this.config.signingKey, kid: this.config.signingKeyId },
                        {
                            [modifyAssertion]: (header, payload) => {
                                header['typ'] = CLIENT_ASSERTION_JWT_TYPE;
                                if (this.assertionClock === undefined) return;
                                const now = Math.floor(this.assertionClock.serverNow() / 1_000);
                                payload['iat'] = now;
                                payload['nbf'] = now;
                                payload['exp'] = now + CLIENT_ASSERTION_LIFETIME_SECONDS;
                            },
                        },
                    ),
                    timeoutMs: this.sdk.timeoutMs,
                    fetch,
                }),
            );
            this.assertionClock = context.clock;
            const response = await runTokenGrant(configuration, fetch, () =>
                clientCredentialsGrant(configuration, parameters),
            );
            return toTokenGrant(response, context.clock);
        } catch (error) {
            if (deadline?.aborted) throw abortReason(deadline);
            if (isUnauthorizedError(error)) {
                throw new AuthenticationError(
                    'PrivateKeyJwtCredentials: client assertion was rejected.',
                    { cause: error },
                );
            }
            throw error;
        }
    }
}
