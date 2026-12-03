import type {
    AuthorizationPolicy as GeneratedAuthorizationPolicy,
    ChangeConfirmationResponse as GeneratedChangeConfirmationResponse,
    ConfirmChangeRequest as GeneratedConfirmChangeRequest,
    GetPolicyResponse as GeneratedGetPolicyResponse,
    JsonElement as GeneratedJsonElement,
    PublishPolicyRequest as GeneratedPublishPolicyRequest,
    UpdatePolicyRequest as GeneratedUpdatePolicyRequest,
} from './generated/public-models.js';

/** Plain JSON object used for free-form OpenAPI `JsonElement` payloads. */
export type JsonElement = Record<string, unknown>;

/** Complete customer-visible authorization policy content with a plain JSON document. */
export type AuthorizationPolicy = Omit<GeneratedAuthorizationPolicy, 'document'> & {
    document: JsonElement;
};

/** Response body for `POST /api/GetPolicy`. */
export type GetPolicyResponse = Omit<GeneratedGetPolicyResponse, 'policy'> & {
    policy: AuthorizationPolicy;
};

/** Request body for `POST /api/PublishPolicy`. */
export type PublishPolicyRequest = Omit<GeneratedPublishPolicyRequest, 'document'> & {
    document: JsonElement;
};

/** Request body for `POST /api/UpdatePolicy`. */
export type UpdatePolicyRequest = Omit<GeneratedUpdatePolicyRequest, 'document'> & {
    document: JsonElement;
};

/**
 * A change waiting for the caller to confirm it: with `POST /api/ConfirmChange`, or on CAS's page
 * at `continueAt` when that is set.
 */
export type ChangeConfirmationResponse = Omit<
    GeneratedChangeConfirmationResponse,
    'passkeyRequest'
> & {
    passkeyRequest?: JsonElement | null;
};

/** Request body for `POST /api/ConfirmChange`. */
export type ConfirmChangeRequest = Omit<GeneratedConfirmChangeRequest, 'passkeyAnswer'> & {
    passkeyAnswer?: JsonElement | null;
};

export function toKiotaJsonElement(value: JsonElement): GeneratedJsonElement {
    return { additionalData: value };
}

export function fromKiotaJsonElement(value: GeneratedJsonElement): JsonElement {
    const out: JsonElement = {};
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

export function mapChangeConfirmationResponse(
    response: GeneratedChangeConfirmationResponse,
): ChangeConfirmationResponse {
    const mapped: ChangeConfirmationResponse = {
        changeId: response.changeId,
        description: response.description,
        expiresAt: response.expiresAt,
    };
    if (response.continueAt !== undefined) {
        mapped.continueAt = response.continueAt;
    }
    if (response.passkeyRequest !== undefined) {
        mapped.passkeyRequest =
            response.passkeyRequest === null
                ? null
                : fromKiotaJsonElement(response.passkeyRequest);
    }
    return mapped;
}

export function mapGetPolicyResponse(response: GeneratedGetPolicyResponse): GetPolicyResponse {
    return {
        policy: {
            ...response.policy,
            document: fromKiotaJsonElement(response.policy.document),
        },
    };
}
