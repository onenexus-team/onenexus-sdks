/**
 * `@onenexus-team/chronicle-client` — typed client for the OneNexus Chronicle
 * Customer Audit History API.
 *
 * Generated from `specs/chronicle/openapi.json` via Microsoft Kiota; consumed
 * via the hand-written {@link ChronicleClient} class which extends `ClientBase`
 * and shares its Kiota `FetchRequestAdapter` and middleware pipeline on every
 * call.
 *
 * Credential primitives, the SDK root (`OneNexusSdk`), HTTP transport
 * (`createKiotaAdapter`), and the typed error hierarchy (`PlatformError` and
 * subclasses) live in `@onenexus-team/sdk-core`. Import from there directly
 * when you need them.
 */

export {
    CHRONICLE_SERVICE_NAME,
    ChronicleClient,
    DEFAULT_CHRONICLE_ENDPOINT,
    type ChronicleClientConfig,
    type ChronicleRequestOptions,
} from './client.js';

// Re-export the generated request/response model interfaces and enum value
// maps. Strict required/non-nullable shapes are emitted by
// `scripts/strict-kiota-models.cs --language typescript`.
export * from './generated/public-models.js';

// Override Kiota's AdditionalDataHolder-backed JsonElement wrappers with plain
// JSON object types adapted cleanly at the ChronicleClient facade boundary.
export type {
    AuditEventDetailResponse,
    AuditEventPayload,
    JsonElement,
} from './json-models.js';
