import {
    type AdditionalDataHolder,
    createUntypedArray,
    createUntypedBoolean,
    createUntypedNull,
    createUntypedNumber,
    createUntypedObject,
    createUntypedString,
    DateOnly,
    Duration,
    type Guid,
    inNodeEnv,
    type ModelSerializerFunction,
    type Parsable,
    type ParsableFactory,
    type ParseNode,
    type ParseNodeFactory,
    type PrimitiveTypesForDeserializationForCollection,
    type SerializationWriter,
    type SerializationWriterFactory,
    serializeUntypedNode,
    TimeOnly,
    type UntypedNode,
} from '@microsoft/kiota-abstractions';
import { JsonParseNode } from '@microsoft/kiota-serialization-json';

const JSON_CONTENT_TYPE = 'application/json';
const PROPERTY_SEPARATOR = ',';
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
 * Stricter guard than Kiota's `isUntypedNode`: Kiota only checks
 * `value.getValue !== undefined`, which misclassifies plain JSON objects such
 * as `{ getValue: 'monthly' }` as Kiota `UntypedNode` instances.
 */
function isRealUntypedNode(value: unknown): value is UntypedNode {
    return (
        typeof value === 'object' &&
        value !== null &&
        typeof (value as { getValue?: unknown }).getValue === 'function'
    );
}

function unwrapUntyped(value: unknown): unknown {
    if (isRealUntypedNode(value)) {
        return unwrapUntyped(value.getValue());
    }
    if (value === null || value === undefined || typeof value !== 'object') {
        return value;
    }
    if (value instanceof Date) {
        return value.toISOString();
    }
    if (value instanceof DateOnly || value instanceof TimeOnly || value instanceof Duration) {
        return value.toString();
    }
    if (Array.isArray(value)) {
        return value.map((item) => unwrapUntyped(item));
    }
    const out: Record<string, unknown> = {};
    for (const key of Object.keys(value)) {
        const entry = (value as Record<string, unknown>)[key];
        if (entry !== undefined) {
            Object.defineProperty(out, key, {
                value: unwrapUntyped(entry),
                writable: true,
                enumerable: true,
                configurable: true,
            });
        }
    }
    return out;
}

/**
 * Recursively converts a plain JavaScript JSON value into a Kiota
 * {@link UntypedNode} tree without mistaking plain properties named `getValue`
 * for Kiota nodes.
 */
export function toUntypedNode(value: unknown): UntypedNode {
    if (isRealUntypedNode(value)) {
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
        for (const key of Object.keys(value)) {
            const entry = (value as Record<string, unknown>)[key];
            if (entry !== undefined) {
                Object.defineProperty(properties, key, {
                    value: toUntypedNode(entry),
                    writable: true,
                    enumerable: true,
                    configurable: true,
                });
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
 * - Uses own-property lookup on field deserializer maps and null-prototype
 *   `additionalData` dictionaries so arbitrary JSON keys such as `toString` or
 *   `__proto__` are never shadowed by `Object.prototype`.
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
        if (isRealUntypedNode(parsableFactory(this)(probe))) {
            return toUntypedNode(this.raw) as unknown as T;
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
        const record = this.raw as Record<string, unknown>;
        for (const key of Object.keys(record)) {
            const value = record[key];
            const deserializer = Object.prototype.hasOwnProperty.call(fields, key)
                ? fields[key]
                : undefined;
            if (deserializer !== undefined) {
                deserializer(new PlatformJsonParseNode(value));
            } else {
                const holder = objectValue as AdditionalDataHolder;
                holder.additionalData ??= Object.create(null) as Record<string, unknown>;
                Object.defineProperty(holder.additionalData, key, {
                    value,
                    writable: true,
                    enumerable: true,
                    configurable: true,
                });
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
 * Kiota JSON {@link SerializationWriter} tailored for OneNexus OpenAPI 3.1
 * contracts:
 *
 * - Escapes every property key via `JSON.stringify(key)` (fixing Kiota's
 *   unescaped key interpolation and empty-key handling).
 * - Unwraps actual Kiota `UntypedNode` values (even when Kiota's no-op
 *   `serializeUntypedNode` is passed) and serializes plain JavaScript objects
 *   passed to untyped properties via `JSON.stringify` without interpreting
 *   plain keys such as `getValue` as `UntypedNode` methods.
 * - Serializes decimal string values passed to `writeNumberValue` cleanly as
 *   JSON strings for OpenAPI 3.1 `type: ["integer", "string"]` request fields.
 */
export class PlatformJsonSerializationWriter implements SerializationWriter {
    onBeforeObjectSerialization: ((value: Parsable) => void) | undefined;
    onAfterObjectSerialization: ((value: Parsable) => void) | undefined;
    onStartObjectSerialization: ((value: Parsable, writer: SerializationWriter) => void) | undefined;

    private readonly writer: string[] = [];

    private writePropertyName(key?: string): void {
        if (key !== undefined) {
            this.writer.push(`${JSON.stringify(key)}:`);
        }
    }

    private removeLastSeparator(): void {
        if (this.writer.length > 0 && this.writer[this.writer.length - 1] === PROPERTY_SEPARATOR) {
            this.writer.pop();
        }
    }

    private writeRawJson(key: string | undefined, json: string): void {
        if (key !== undefined) {
            this.writePropertyName(key);
        }
        this.writer.push(json);
        if (key !== undefined) {
            this.writer.push(PROPERTY_SEPARATOR);
        }
    }

    writeStringValue = (key?: string, value?: string | null): void => {
        if (value === undefined) {
            return;
        }
        if (value === null) {
            this.writeNullValue(key);
            return;
        }
        this.writeRawJson(key, JSON.stringify(value));
    };

    writeBooleanValue = (key?: string, value?: boolean | null): void => {
        if (value === undefined) {
            return;
        }
        if (value === null) {
            this.writeNullValue(key);
            return;
        }
        this.writeRawJson(key, `${value}`);
    };

    writeNumberValue = (key?: string, value?: number | null): void => {
        if (value === undefined) {
            return;
        }
        if (value === null) {
            this.writeNullValue(key);
            return;
        }
        if (typeof (value as unknown) === 'string') {
            this.writeStringValue(key, value as unknown as string);
            return;
        }
        if (!Number.isFinite(value)) {
            throw new RangeError('JSON does not support non-finite numbers.');
        }
        this.writeRawJson(key, `${value}`);
    };

    writeGuidValue = (key?: string, value?: Guid | null): void => {
        if (value === undefined) {
            return;
        }
        if (value === null) {
            this.writeNullValue(key);
            return;
        }
        this.writeRawJson(key, JSON.stringify(value));
    };

    writeDateValue = (key?: string, value?: Date | null): void => {
        this.writeStringValue(key, value === null ? null : value?.toISOString());
    };

    writeDateOnlyValue = (key?: string, value?: DateOnly | null): void => {
        this.writeStringValue(key, value === null ? null : value?.toString());
    };

    writeTimeOnlyValue = (key?: string, value?: TimeOnly | null): void => {
        this.writeStringValue(key, value === null ? null : value?.toString());
    };

    writeDurationValue = (key?: string, value?: Duration | null): void => {
        this.writeStringValue(key, value === null ? null : value?.toString());
    };

    writeNullValue = (key?: string): void => {
        this.writeRawJson(key, 'null');
    };

    writeByteArrayValue = (key?: string, value?: ArrayBuffer | null): void => {
        if (value === undefined) {
            return;
        }
        if (value === null) {
            this.writeNullValue(key);
            return;
        }
        const b64 = inNodeEnv()
            ? Buffer.from(value).toString('base64')
            : btoa(
                  Array.from(new Uint8Array(value), (byte) => String.fromCharCode(byte)).join(''),
              );
        this.writeStringValue(key, b64);
    };

    writeCollectionOfPrimitiveValues = <T>(key?: string, values?: T[] | null): void => {
        if (values === undefined) {
            return;
        }
        if (values === null) {
            this.writeNullValue(key);
            return;
        }
        if (key !== undefined) {
            this.writePropertyName(key);
        }
        this.writer.push('[');
        values.forEach((v, idx) => {
            if (v === undefined) {
                this.writeNullValue(undefined);
            } else {
                this.writeAnyValue(undefined, v);
            }
            if (idx + 1 < values.length) {
                this.writer.push(PROPERTY_SEPARATOR);
            }
        });
        this.writer.push(']');
        if (key !== undefined) {
            this.writer.push(PROPERTY_SEPARATOR);
        }
    };

    writeCollectionOfObjectValues = <T extends Parsable>(
        key: string,
        values: T[] | null | undefined,
        serializerMethod: ModelSerializerFunction<T>,
    ): void => {
        if (values === undefined) {
            return;
        }
        if (values === null) {
            this.writeNullValue(key);
            return;
        }
        if (key !== undefined) {
            this.writePropertyName(key);
        }
        this.writer.push('[');
        values.forEach((v, idx) => {
            this.writeObjectValue(undefined, v, serializerMethod);
            if (idx + 1 < values.length) {
                this.writer.push(PROPERTY_SEPARATOR);
            }
        });
        this.writer.push(']');
        if (key !== undefined) {
            this.writer.push(PROPERTY_SEPARATOR);
        }
    };

    writeObjectValue = <T extends Parsable>(
        key: string | undefined,
        value: T | null,
        serializerMethod?: ModelSerializerFunction<T>,
    ): void => {
        if (value === undefined) {
            return;
        }
        if (value === null) {
            this.writeNullValue(key);
            return;
        }
        if (
            serializerMethod === undefined ||
            (serializerMethod as unknown) === serializeUntypedNode ||
            isRealUntypedNode(value)
        ) {
            const plain = unwrapUntyped(value);
            this.writeRawJson(key, stringifyFiniteJson(plain));
            return;
        }
        if (key !== undefined) {
            this.writePropertyName(key);
        }
        this.onBeforeObjectSerialization?.(value);
        this.writer.push('{');
        this.onStartObjectSerialization?.(value, this);
        serializerMethod(this, value);
        this.onAfterObjectSerialization?.(value);
        this.removeLastSeparator();
        this.writer.push('}');
        if (key !== undefined) {
            this.writer.push(PROPERTY_SEPARATOR);
        }
    };

    writeEnumValue = <T>(key?: string, ...values: (T | undefined | null)[]): void => {
        if (values.length === 0) {
            return;
        }
        if (values.length === 1 && values[0] === null) {
            this.writeNullValue(key);
            return;
        }
        const rawValues = values
            .filter((x): x is T => x !== undefined && x !== null)
            .map((x) => `${String(x)}`);
        if (rawValues.length > 0) {
            this.writeStringValue(key, rawValues.join(', '));
        }
    };

    writeCollectionOfEnumValues = <T>(key?: string, values?: (T | undefined | null)[]): void => {
        if (values === undefined) {
            return;
        }
        if (values === null) {
            this.writeNullValue(key);
            return;
        }
        const rawValues = values
            .filter((x): x is T => x !== undefined && x !== null)
            .map((x) => `${String(x)}`);
        this.writeRawJson(key, JSON.stringify(rawValues));
    };

    writeAdditionalData = (additionalData: Record<string, unknown> | undefined): void => {
        if (additionalData === undefined) {
            return;
        }
        for (const key of Object.keys(additionalData)) {
            this.writeAnyValue(key, additionalData[key]);
        }
    };

    getSerializedContent = (): ArrayBuffer => {
        return new TextEncoder().encode(this.writer.join('')).buffer;
    };

    private writeAnyValue(key: string | undefined, value: unknown): void {
        if (value === undefined) {
            return;
        }
        if (value === null) {
            this.writeNullValue(key);
            return;
        }
        if (typeof value === 'boolean') {
            this.writeBooleanValue(key, value);
        } else if (typeof value === 'string') {
            this.writeStringValue(key, value);
        } else if (typeof value === 'number') {
            this.writeNumberValue(key, value);
        } else if (value instanceof Date) {
            this.writeDateValue(key, value);
        } else if (value instanceof DateOnly) {
            this.writeDateOnlyValue(key, value);
        } else if (value instanceof TimeOnly) {
            this.writeTimeOnlyValue(key, value);
        } else if (value instanceof Duration) {
            this.writeDurationValue(key, value);
        } else if (Array.isArray(value)) {
            this.writeCollectionOfPrimitiveValues(key, value);
        } else if (typeof value === 'object') {
            const plain = unwrapUntyped(value);
            this.writeRawJson(key, stringifyFiniteJson(plain));
        } else {
            throw new Error(`encountered unknown value type during serialization ${typeof value}`);
        }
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

function stringifyFiniteJson(value: unknown): string {
    return JSON.stringify(value, (_key, item: unknown) => {
        if (typeof item === 'number' && !Number.isFinite(item)) {
            throw new RangeError('JSON does not support non-finite numbers.');
        }
        return item;
    });
}
