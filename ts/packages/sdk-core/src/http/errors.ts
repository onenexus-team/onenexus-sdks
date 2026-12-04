/**
 * RFC 9457 Problem Details (https://www.rfc-editor.org/rfc/rfc9457.html)
 * mapping for OneNexus platform RPC errors.
 *
 * The `code` extension is the canonical classifier; HTTP status is derived
 * from it. Both are always present and consistent.
 */

import { abortReason, getResponseSignal, isAbortError } from '../internal.js';

/**
 * Initialiser for {@link PlatformError}. Mirrors the RFC 9457 member names
 * plus the platform-specific `code`, `requestId`, and `fieldErrors`
 * extensions.
 */
export interface PlatformErrorInit {
    readonly code: string;
    readonly status: number;
    readonly detail: string;
    readonly type?: string | undefined;
    readonly title?: string | undefined;
    readonly instance?: string | undefined;
    readonly requestId?: string | undefined;
    readonly fieldErrors?: Readonly<Record<string, readonly string[]>> | undefined;
}

/**
 * Base class for every platform RPC error. Subclassed per `code` value so
 * consumers can branch on `instanceof InvalidArgumentError` etc.
 *
 * The constructor sets `name` from `new.target` so subclass instances stamp
 * the correct class name without each subclass having to set it manually.
 */
export class PlatformError extends Error {
    readonly code: string;
    readonly status: number;
    readonly detail: string;
    /** Mapped from RFC 9457 `type` — renamed to avoid clashing with `Error.type`. */
    readonly problemType: string | undefined;
    readonly title: string | undefined;
    readonly instance: string | undefined;
    readonly requestId: string | undefined;
    readonly fieldErrors: Readonly<Record<string, readonly string[]>> | undefined;

    constructor(init: PlatformErrorInit) {
        super(init.detail);
        this.name = new.target.name;
        this.code = init.code;
        this.status = init.status;
        this.detail = init.detail;
        this.problemType = init.type;
        this.title = init.title;
        this.instance = init.instance;
        this.requestId = init.requestId;
        this.fieldErrors = init.fieldErrors;
    }
}

/**
 * Error thrown for non-2xx HTTP responses whose body is not an RFC 9457
 * Problem Details payload (for example an HTML 502 page from an upstream
 * proxy).
 */
export class HttpResponseError extends Error {
    readonly response: Response;
    readonly status: number;

    constructor(response: Response) {
        const suffix = response.statusText ? ` ${response.statusText}` : '';
        super(`HTTP ${response.status.toString()}${suffix}`);
        this.name = new.target.name;
        this.response = response;
        this.status = response.status;
    }
}

/** `code = "invalid_argument"` (HTTP 400). `fieldErrors` carries per-field details. */
export class InvalidArgumentError extends PlatformError {}
/** `code = "unauthenticated"` (HTTP 401). */
export class UnauthenticatedError extends PlatformError {}
/** `code = "forbidden"` (HTTP 403). */
export class ForbiddenError extends PlatformError {}
/** `code = "not_found"` (HTTP 404). */
export class NotFoundError extends PlatformError {}
/** `code = "already_exists"` (HTTP 409). */
export class AlreadyExistsError extends PlatformError {}
/** `code = "failed_precondition"` (HTTP 409). */
export class FailedPreconditionError extends PlatformError {}
/** `code = "resource_exhausted"` (HTTP 429). */
export class ResourceExhaustedError extends PlatformError {}
/** `code = "unavailable"` (HTTP 502/503/504). */
export class UnavailableError extends PlatformError {}
/** `code = "internal"` (HTTP 500). Catch-all server failure. */
export class InternalError extends PlatformError {}

type PlatformErrorCtor = new (init: PlatformErrorInit) => PlatformError;

/** Code → subclass constructor lookup. Uses a `Map` so prototype keys such as `toString` never collide. */
const CODE_TO_CLASS: ReadonlyMap<string, PlatformErrorCtor> = new Map<string, PlatformErrorCtor>([
    ['invalid_argument', InvalidArgumentError],
    ['unauthenticated', UnauthenticatedError],
    ['forbidden', ForbiddenError],
    ['not_found', NotFoundError],
    ['already_exists', AlreadyExistsError],
    ['failed_precondition', FailedPreconditionError],
    ['resource_exhausted', ResourceExhaustedError],
    ['unavailable', UnavailableError],
    ['internal', InternalError],
]);

/** HTTP status → fallback code when the body has no `code` extension. */
function statusToCode(status: number): string {
    if (status === 400) return 'invalid_argument';
    if (status === 401) return 'unauthenticated';
    if (status === 403) return 'forbidden';
    if (status === 404) return 'not_found';
    if (status === 409) return 'already_exists';
    if (status === 429) return 'resource_exhausted';
    if (status === 502 || status === 503 || status === 504) return 'unavailable';
    return 'internal';
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function optionalString(body: Record<string, unknown>, key: string): string | undefined {
    if (!Object.hasOwn(body, key)) return undefined;
    const value = body[key];
    return typeof value === 'string' ? value : undefined;
}

function parseFieldErrors(
    value: unknown,
): Readonly<Record<string, readonly string[]>> | undefined {
    if (!isPlainObject(value)) return undefined;
    const result: Record<string, string[]> = {};
    let hasEntry = false;
    for (const [field, raw] of Object.entries(value)) {
        if (Array.isArray(raw)) {
            const messages = raw.filter((item): item is string => typeof item === 'string');
            if (messages.length > 0) {
                result[field] = messages;
                hasEntry = true;
            }
        } else if (typeof raw === 'string') {
            result[field] = [raw];
            hasEntry = true;
        }
    }
    return hasEntry ? result : undefined;
}

/**
 * Parse a non-2xx Fetch {@link Response} into a typed {@link PlatformError}
 * when its body is RFC 9457 Problem Details (`application/problem+json` or
 * Problem-Details-shaped `application/json`).
 *
 * Returns `undefined` when the response is not JSON or does not resemble a
 * Problem Details object; the original response remains unread because parsing
 * reads from `response.clone()`.
 */
export async function parseResponseError(response: Response): Promise<PlatformError | undefined> {
    const signal = getResponseSignal(response);
    if (signal?.aborted) throw abortReason(signal);

    const contentType = (response.headers.get('content-type') ?? '').toLowerCase();
    const isProblemJson =
        contentType.includes('application/problem+json') ||
        contentType.includes('application/json');

    if (!isProblemJson) return undefined;

    let body: unknown;
    try {
        body = await response.clone().json();
    } catch (error) {
        if (signal?.aborted) throw abortReason(signal);
        if (isAbortError(error)) throw error;
        return undefined;
    }

    if (!isPlainObject(body)) return undefined;

    const rawCode = optionalString(body, 'code');
    const title = optionalString(body, 'title');
    const detail = optionalString(body, 'detail');
    const type = optionalString(body, 'type');

    // Require at least one string RFC 9457/platform member to avoid misidentifying `{}` or unrelated JSON.
    if (rawCode === undefined && title === undefined && detail === undefined && type === undefined) {
        return undefined;
    }

    const code = rawCode ?? statusToCode(response.status);
    const Ctor = CODE_TO_CLASS.get(code.toLowerCase()) ?? PlatformError;
    const rawStatus = Object.hasOwn(body, 'status') ? body['status'] : undefined;
    const status =
        typeof rawStatus === 'number' && Number.isInteger(rawStatus) ? rawStatus : response.status;

    const init: PlatformErrorInit = {
        code,
        status,
        detail: detail ?? title ?? `HTTP ${response.status.toString()}`,
        type,
        title,
        instance: optionalString(body, 'instance'),
        requestId: optionalString(body, 'requestId'),
        fieldErrors: Object.hasOwn(body, 'errors') ? parseFieldErrors(body['errors']) : undefined,
    };
    return new Ctor(init);
}

/**
 * Convert an unknown thrown value into a typed {@link PlatformError} where
 * possible.
 *
 * - An {@link HttpResponseError} whose response body is RFC 9457 Problem
 *   Details is converted to the matching {@link PlatformError} subclass.
 * - Anything else (network errors, abort errors, non-JSON 5xx bodies) is
 *   returned unchanged so the caller can handle it directly.
 */
export async function parseHttpError(error: unknown): Promise<unknown> {
    if (!(error instanceof HttpResponseError)) return error;
    return (await parseResponseError(error.response)) ?? error;
}
