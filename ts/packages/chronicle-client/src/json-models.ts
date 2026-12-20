import type {
    AuditEventDetailResponse as GeneratedAuditEventDetailResponse,
    JsonElement as GeneratedJsonElement,
} from './generated/public-models.js';

/** Plain JSON object used for free-form audit event payloads. */
export type AuditEventPayload = Record<string, unknown>;

/** Plain JSON object alias matching the OpenAPI `JsonElement` schema name. */
export type JsonElement = AuditEventPayload;

/** Response body for `POST /api/GetAuditEvent` with a plain JSON object `payload`. */
export type AuditEventDetailResponse = Omit<GeneratedAuditEventDetailResponse, 'payload'> & {
    payload: AuditEventPayload;
};

export function fromKiotaJsonElement(
    value: GeneratedJsonElement | null | undefined,
): AuditEventPayload {
    if (value === null || value === undefined || typeof value !== 'object' || Array.isArray(value)) {
        throw new Error('Chronicle GetAuditEvent returned a response without a payload object.');
    }
    const out: AuditEventPayload = {};
    const source = value.additionalData;
    if (source !== undefined) {
        for (const key of Object.keys(source)) {
            Object.defineProperty(out, key, {
                value: source[key],
                writable: true,
                enumerable: true,
                configurable: true,
            });
        }
    }
    return out;
}

export function mapAuditEventDetailResponse(
    response: GeneratedAuditEventDetailResponse,
): AuditEventDetailResponse {
    return {
        ...response,
        payload: fromKiotaJsonElement(response.payload),
    };
}
