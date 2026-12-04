import { readFile } from 'node:fs/promises';

import type { ServerMetadata } from 'openid-client';

import type { AccessToken, ClientContext, Credentials } from '../credentials/credentials.js';
import {
    WORKLOAD_IDENTITY_GRANT_TYPE,
    WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE,
    WorkloadIdentityCredentials,
} from '../credentials/workload-identity.js';
import type { OneNexusSdk } from '../sdk.js';

export { WORKLOAD_IDENTITY_GRANT_TYPE, WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE };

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
 */
export class WorkloadIdentityFileCredentials implements Credentials {
    private readonly inner: WorkloadIdentityCredentials;

    constructor(config: WorkloadIdentityFileCredentialsConfig = {}) {
        const tokenPath = config.tokenPath ?? DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH;
        this.inner = new WorkloadIdentityCredentials({
            ...config,
            subjectTokenProvider: async (signal?: AbortSignal) => {
                // Read on every refresh — the runtime rotates the projection in place.
                const identityToken = (
                    await readFile(tokenPath, {
                        encoding: 'utf-8',
                        ...(signal !== undefined && { signal }),
                    })
                ).trim();
                if (identityToken.length === 0) {
                    throw new Error(`Workload identity token file '${tokenPath}' is empty.`);
                }
                return identityToken;
            },
        });
    }

    resolve(context: ClientContext, signal?: AbortSignal): Promise<AccessToken> {
        return this.inner.resolve(context, signal);
    }
}
