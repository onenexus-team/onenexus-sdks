import {
    type AdditionalDataHolder,
    createUntypedArray,
    createUntypedBoolean,
    createUntypedNull,
    createUntypedNumber,
    createUntypedObject,
    createUntypedString,
    type DateOnly,
    type Duration,
    type Guid,
    isUntypedNode,
    type ModelSerializerFunction,
    type Parsable,
    type ParsableFactory,
    type ParseNode,
    type ParseNodeFactory,
    type PrimitiveTypesForDeserializationForCollection,
    type SerializationWriter,
    type SerializationWriterFactory,
    type TimeOnly,
    type UntypedNode,
} from '@microsoft/kiota-abstractions';
import { JsonParseNode, JsonSerializationWriter } from '@microsoft/kiota-serialization-json';

const JSON_CONTENT_TYPE = 'application/json';
const NUMERIC_STRING_PATTERN = /^-?(?:0|[1-9]\d*)(?:\.\d+)?$/;

function parseJsonNumber(raw: unknown): number | undefined {
    if (typeof raw === 'number') {
        return raw;
    }
    if (typeof raw === 'string' && NUMERIC_STRING_PATTERN.test(raw)) {
        const parsed = Number(raw);
        return Number.isFinite(parsed) ? parsed : undefined;
    }
    return undefined;
}

function isJsonContentType(contentType: string): boolean {
    const mediaType = contentType.split(';')[0]?.trim().toLowerCase() ?? '';
    return mediaType === JSON_CONTENT_TYPE || mediaType.endsWith('+json');
}

/**
 * Recursively converts a plain JavaScript JSON value into a Kiota
 * {@link UntypedNode} tree so Kiota's JSON writer serializes its full contents
 * instead of emitting `{}` for untyped/free-form OpenAPI objects.
 */
export function toUntypedNode(value: unknown): UntypedNode {
    if (isUntypedNode(value)) {
        return value;
    }
    if (value === null || value === undefined) {
        return createUntypedNull();
    }
    if (typeof value === 'boolean') {
        return createUntypedBoolean(value);
    }
    if (typeof value === 'number') {
        return createUntypedNumber(value);
    }
    if (typeof value === 'string') {
        return createUntypedString(value);
    }
    if (value instanceof Date) {
        return createUntypedString(value.toISOString());
    }
    if (Array.isArray(value)) {
        return createUntypedArray(value.map((item) => toUntypedNode(item)));
    }
    if (typeof value === 'object') {
        const properties: Record<string, UntypedNode> = {};
        for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
            if (v !== undefined) {
                properties[k] = toUntypedNode(v);
            }
        }
        return createUntypedObject(properties);
    }
    throw new Error(`Unsupported JSON value type during serialization: ${typeof value}`);
}

/**
 * Kiota JSON {@link ParseNode} tailored for OneNexus OpenAPI 3.1 contracts:
 *
 * - Preserves explicit JSON `null` values on both nullable objects (returning
 *   `null` instead of instantiating `{}`) and nullable scalars/collections
 *   (returning `null` instead of `undefined`).
 * - Parses decimal numeric strings in `getNumberValue()` and numeric primitive
 *   arrays so ASP.NET Core OpenAPI 3.1 `type: ["integer", "string"]` fields
 *   deserialize consistently regardless of wire representation.
 */
export class PlatformJsonParseNode implements ParseNode {
    onBeforeAssignFieldValues: ((value: Parsable) => void) | undefined;
    onAfterAssignFieldValues: ((value: Parsable) => void) | undefined;

    private readonly raw: unknown;
    private readonly inner: JsonParseNode;

    constructor(jsonNode: unknown) {
        this.raw = jsonNode;
        this.inner = new JsonParseNode(jsonNode);
    }

    getStringValue = (): string | undefined => {
        if (this.raw === null) {
            return null as unknown as string | undefined;
        }
        return this.inner.getStringValue();
    };

    getChildNode = (identifier: string): ParseNode | undefined => {
        if (this.raw !== null && typeof this.raw === 'object' && !Array.isArray(this.raw)) {
            const record = this.raw as Record<string, unknown>;
            if (Object.prototype.hasOwnProperty.call(record, identifier) && record[identifier] !== undefined) {
                return new PlatformJsonParseNode(record[identifier]);
            }
        }
        return undefined;
    };

    getBooleanValue = (): boolean | undefined => {
        if (this.raw === null) {
            return null as unknown as boolean | undefined;
        }
        return this.inner.getBooleanValue();
    };

    getNumberValue = (): number | undefined => {
        if (this.raw === null) {
            return null as unknown as number | undefined;
        }
        return parseJsonNumber(this.raw);
    };

    getGuidValue = (): Guid | undefined => {
        if (this.raw === null) {
            return null as unknown as Guid | undefined;
        }
        return this.inner.getGuidValue();
    };

    getDateValue = (): Date | undefined => {
        if (this.raw === null) {
            return null as unknown as Date | undefined;
        }
        return this.inner.getDateValue();
    };

    getDateOnlyValue = (): DateOnly | undefined => {
        if (this.raw === null) {
            return null as unknown as DateOnly | undefined;
        }
        return this.inner.getDateOnlyValue();
    };

    getTimeOnlyValue = (): TimeOnly | undefined => {
        if (this.raw === null) {
            return null as unknown as TimeOnly | undefined;
        }
        return this.inner.getTimeOnlyValue();
    };

    getDurationValue = (): Duration | undefined => {
        if (this.raw === null) {
            return null as unknown as Duration | undefined;
        }
        return this.inner.getDurationValue();
    };

    getByteArrayValue(): ArrayBuffer | undefined {
        if (this.raw === null) {
            return null as unknown as ArrayBuffer | undefined;
        }
        return this.inner.getByteArrayValue();
    }

    getCollectionOfPrimitiveValues = <T>(
        primitiveType: PrimitiveTypesForDeserializationForCollection,
    ): T[] | undefined => {
        if (this.raw === null) {
            return null as unknown as T[] | undefined;
        }
        if (primitiveType === 'number' && Array.isArray(this.raw)) {
            return this.raw.map((item) => {
                if (item === null) {
                    return null as unknown as T;
                }
                const parsed = parseJsonNumber(item);
                if (parsed === undefined) {
                    throw new Error(`encountered an unsupported type during deserialization ${typeof item}`);
                }
                return parsed as unknown as T;
            });
        }
        return this.inner.getCollectionOfPrimitiveValues<T>(primitiveType);
    };

    getCollectionOfObjectValues = <T extends Parsable>(
        parsableFactory: ParsableFactory<T>,
    ): T[] | undefined => {
        if (this.raw === null) {
            return null as unknown as T[] | undefined;
        }
        if (!Array.isArray(this.raw)) {
            return undefined;
        }
        return this.raw.map((item) => new PlatformJsonParseNode(item).getObjectValue(parsableFactory));
    };

    getObjectValue = <T extends Parsable>(parsableFactory: ParsableFactory<T>): T => {
        const probe = {} as Partial<T>;
        if (isUntypedNode(parsableFactory(this)(probe))) {
            return this.inner.getObjectValue(parsableFactory);
        }
        if (this.raw === null) {
            return null as unknown as T;
        }
        if (typeof this.raw !== 'object' || Array.isArray(this.raw)) {
            return undefined as unknown as T;
        }

        const objectValue = {} as T;
        this.onBeforeAssignFieldValues?.(objectValue);

        const fields = parsableFactory(this)(objectValue);
        for (const [key, value] of Object.entries(this.raw as Record<string, unknown>)) {
            const deserializer = fields[key];
            if (deserializer !== undefined) {
                deserializer(new PlatformJsonParseNode(value));
            } else {
                const holder = objectValue as AdditionalDataHolder;
                holder.additionalData ??= {};
                holder.additionalData[key] = value;
            }
        }

        this.onAfterAssignFieldValues?.(objectValue);
        return objectValue;
    };

    getCollectionOfEnumValues = <T>(type: unknown): T[] => {
        if (this.raw === null) {
            return null as unknown as T[];
        }
        return this.inner.getCollectionOfEnumValues<T>(type);
    };

    getEnumValue = <T>(type: unknown): T | undefined => {
        if (this.raw === null) {
            return null as unknown as T | undefined;
        }
        return this.inner.getEnumValue<T>(type);
    };
}

/**
 * {@link ParseNodeFactory} creating {@link PlatformJsonParseNode} trees for
 * `application/json` and `+json` payloads (such as `application/problem+json`).
 */
export class PlatformJsonParseNodeFactory implements ParseNodeFactory {
    getValidContentType(): string {
        return JSON_CONTENT_TYPE;
    }

    getRootParseNode(contentType: string, content: ArrayBuffer): ParseNode {
        if (content === undefined || content === null) {
            throw new Error('content cannot be undefined or empty');
        }
        if (!contentType) {
            throw new Error('content type cannot be undefined or empty');
        }
        if (!isJsonContentType(contentType)) {
            throw new Error(`expected a ${JSON_CONTENT_TYPE} content type`);
        }
        const contentAsStr = new TextDecoder().decode(content);
        const parsed: unknown = JSON.parse(contentAsStr);
        return new PlatformJsonParseNode(parsed);
    }
}

/**
 * Kiota JSON {@link SerializationWriter} that also serializes plain JS objects
 * passed to untyped (`serializerMethod === undefined`) properties instead of
 * dropping their properties as `{}`.
 */
export class PlatformJsonSerializationWriter extends JsonSerializationWriter {
    override writeObjectValue<T extends Parsable>(
        key: string | undefined,
        value: T | null,
        serializerMethod?: ModelSerializerFunction<T>,
    ): void {
        if (
            serializerMethod === undefined &&
            value !== undefined &&
            value !== null &&
            !isUntypedNode(value)
        ) {
            super.writeObjectValue(
                key,
                toUntypedNode(value) as unknown as T,
                undefined as unknown as ModelSerializerFunction<T>,
            );
            return;
        }
        super.writeObjectValue(
            key,
            value,
            serializerMethod as unknown as ModelSerializerFunction<T>,
        );
    }
}

/** {@link SerializationWriterFactory} producing {@link PlatformJsonSerializationWriter}. */
export class PlatformJsonSerializationWriterFactory implements SerializationWriterFactory {
    getValidContentType(): string {
        return JSON_CONTENT_TYPE;
    }

    getSerializationWriter(contentType: string): SerializationWriter {
        if (!contentType) {
            throw new Error('content type cannot be undefined or empty');
        }
        if (!isJsonContentType(contentType)) {
            throw new Error(`expected a ${JSON_CONTENT_TYPE} content type`);
        }
        return new PlatformJsonSerializationWriter();
    }
}
