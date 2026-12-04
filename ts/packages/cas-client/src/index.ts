/**
 * `@onenexus-team/cas-client` — typed client for the Central Auth Service.
 *
 * Generated from `specs/cas/openapi.json` via Microsoft Kiota; consumed via
 * the hand-written {@link CasClient} class which extends `ClientBase` and
 * shares its Kiota `FetchRequestAdapter` and middleware pipeline on every call.
 *
 * Credential primitives, the SDK root (`OneNexusSdk`), HTTP transport
 * (`createKiotaAdapter`), and the typed error hierarchy (`PlatformError` and
 * subclasses) live in `@onenexus-team/sdk-core`. Import from there directly
 * when you need them.
 */

export {
    CasClient,
    type CasClientConfig,
    type CasMutationOptions,
    type CasRequestOptions,
} from './client.js';
export { resolveAssumeS3RoleBaseUrl } from './routing.js';

// Re-export the generated request/response model interfaces and enum value
// maps. Strict required/non-nullable shapes are emitted by
// `scripts/strict-kiota-models.cs --language typescript`.
export * from './generated/public-models.js';

// Override Kiota's AdditionalDataHolder-backed JsonElement wrappers with plain
// JSON object types adapted cleanly at the CasClient facade boundary.
export type {
    AuthorizationPolicy,
    ChangeConfirmationResponse,
    ConfirmChangeRequest,
    GetPolicyResponse,
    JsonElement,
    PublishPolicyRequest,
    UpdatePolicyRequest,
} from './json-models.js';
