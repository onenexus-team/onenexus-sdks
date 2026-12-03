/**
 * `@onenexus-team/cas-support-client` — typed client for the Central Auth Service
 * Support API (`/support-api/*`).
 *
 * Generated from `specs/cas-support/openapi.json` via Microsoft Kiota; consumed
 * via the hand-written {@link CasSupportClient} class which extends `ClientBase`
 * and shares its Kiota `FetchRequestAdapter` and middleware pipeline on every
 * call.
 *
 * This is a distinct API surface from `@onenexus-team/cas-client` (the regular CAS
 * `/api/*` RPCs). Credential primitives, the HTTP transport (`createKiotaAdapter`),
 * and the typed error hierarchy (`PlatformError` and subclasses) live in
 * `@onenexus-team/sdk-core`. Import from there directly when you need them.
 */

export {
    CasSupportClient,
    type CasSupportClientConfig,
    type CasSupportRequestOptions,
} from './client.js';

// Re-export the generated request/response model interfaces and enum value
// maps. Strict required/non-nullable shapes are emitted by
// `scripts/strict-kiota-models.cs --language typescript`.
export * from './generated/public-models.js';
