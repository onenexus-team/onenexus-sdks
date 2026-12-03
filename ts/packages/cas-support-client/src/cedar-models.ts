import type {
    CedarDiagnosticEntity as GeneratedCedarDiagnosticEntity,
    CedarDiagnosticEntityUid,
    EvaluateAuthorizationRequest as GeneratedEvaluateAuthorizationRequest,
    EvaluateAuthorizationResponse as GeneratedEvaluateAuthorizationResponse,
} from './generated/public-models.js';

/** Plain JSON object used for free-form OpenAPI `JsonElement` payloads. */
export type JsonElement = Record<string, unknown>;

/** A Cedar Boolean diagnostic value. */
export interface CedarDiagnosticBooleanValue {
    kind: 'boolean';
    /** The Boolean value. */
    value: boolean;
}

/** A Cedar signed 64-bit integer diagnostic value. */
export interface CedarDiagnosticLongValue {
    kind: 'long';
    /** The integer value. */
    value: number | string;
}

/** A Cedar string diagnostic value. */
export interface CedarDiagnosticStringValue {
    kind: 'string';
    /** The string value. */
    value: string;
}

/** A Cedar entity-reference diagnostic value. */
export interface CedarDiagnosticEntityUidValue {
    kind: 'entity';
    /** The referenced entity UID. */
    value: CedarDiagnosticEntityUid;
}

/** A Cedar set diagnostic value. */
export interface CedarDiagnosticSetValue {
    kind: 'set';
    /** The set elements. */
    elements: CedarDiagnosticValue[];
}

/** A Cedar record diagnostic value. */
export interface CedarDiagnosticRecordValue {
    kind: 'record';
    /** Record fields keyed by their Cedar field name. */
    fields: Record<string, CedarDiagnosticValue>;
}

/** A Cedar extension diagnostic value. */
export interface CedarDiagnosticExtensionValue {
    kind: 'extension';
    /** The Cedar extension function, such as `ip` or `datetime`. */
    function: string;
    /** The extension value's canonical Cedar text representation. */
    value: string;
}

/**
 * A Cedar value in the diagnostic entity graph. The `kind` discriminator
 * selects the concrete shape: `boolean`, `long`, `string`, `entity`, `set`,
 * `record`, or `extension`.
 */
export type CedarDiagnosticValue =
    | CedarDiagnosticBooleanValue
    | CedarDiagnosticLongValue
    | CedarDiagnosticStringValue
    | CedarDiagnosticEntityUidValue
    | CedarDiagnosticSetValue
    | CedarDiagnosticRecordValue
    | CedarDiagnosticExtensionValue;

/** Entity attributes keyed by their Cedar attribute name. */
export type CedarDiagnosticEntityAttributes = Record<string, CedarDiagnosticValue>;

/** Native Cedar tags keyed by tag name. */
export type CedarDiagnosticEntityTags = Record<string, CedarDiagnosticValue>;

/**
 * One entity supplied to Cedar for a privileged support authorization
 * evaluation, with typed attribute and tag maps exposed directly on
 * `attributes` and `tags`.
 */
export interface CedarDiagnosticEntity {
    /** The entity's Cedar UID. */
    uid: CedarDiagnosticEntityUid;
    /** Entity attributes keyed by their Cedar attribute name. */
    attributes: CedarDiagnosticEntityAttributes;
    /** The entity's direct parent UIDs. */
    parents: CedarDiagnosticEntityUid[];
    /** Native Cedar tags keyed by tag name. */
    tags: CedarDiagnosticEntityTags;
}

/** Request body for `POST /support-api/EvaluateAuthorization`. */
export type EvaluateAuthorizationRequest = Omit<
    GeneratedEvaluateAuthorizationRequest,
    'context'
> & {
    /**
     * Flat JSON object of request-context facts. Values use their natural JSON
     * scalar representation; the packaged service catalogue supplies the
     * authoritative Cedar type.
     */
    context?: JsonElement;
};

/** Support authorization-evaluation response with typed Cedar diagnostic entities. */
export type EvaluateAuthorizationResponse = Omit<
    GeneratedEvaluateAuthorizationResponse,
    'cedarEntities'
> & {
    cedarEntities: CedarDiagnosticEntity[];
};

export function toWireEvaluateAuthorizationRequest(
    req: EvaluateAuthorizationRequest,
): GeneratedEvaluateAuthorizationRequest {
    return {
        principal: req.principal,
        action: req.action,
        resource: req.resource,
        ...(req.context !== undefined && {
            context: req.context as unknown as NonNullable<
                GeneratedEvaluateAuthorizationRequest['context']
            >,
        }),
    };
}

function copyAdditionalData(
    source: Record<string, unknown> | undefined,
): Record<string, CedarDiagnosticValue> {
    const target: Record<string, CedarDiagnosticValue> = {};
    if (source === undefined) {
        return target;
    }
    for (const key of Object.keys(source)) {
        Object.defineProperty(target, key, {
            value: source[key],
            writable: true,
            enumerable: true,
            configurable: true,
        });
    }
    return target;
}

function mapCedarDiagnosticEntity(entity: GeneratedCedarDiagnosticEntity): CedarDiagnosticEntity {
    return {
        uid: entity.uid,
        parents: entity.parents,
        attributes: copyAdditionalData(entity.attributes?.additionalData),
        tags: copyAdditionalData(entity.tags?.additionalData),
    };
}

export function mapEvaluateAuthorizationResponse(
    response: GeneratedEvaluateAuthorizationResponse,
): EvaluateAuthorizationResponse {
    return {
        ...response,
        cedarEntities: response.cedarEntities.map(mapCedarDiagnosticEntity),
    };
}
