import { describe, expect, it } from 'vitest';

import {
    AlreadyExistsError,
    FailedPreconditionError,
    ForbiddenError,
    HttpResponseError,
    InternalError,
    InvalidArgumentError,
    NotFoundError,
    parseHttpError,
    parseResponseError,
    PlatformError,
    ResourceExhaustedError,
    UnauthenticatedError,
    UnavailableError,
} from '../../src/http/errors.js';

function makeResponse(body: unknown, init: { status: number; contentType?: string }): Response {
    const headers = new Headers({
        'content-type': init.contentType ?? 'application/problem+json',
    });
    return new Response(typeof body === 'string' ? body : JSON.stringify(body), {
        status: init.status,
        headers,
    });
}

function makeHttpError(
    body: unknown,
    init: { status: number; contentType?: string },
): HttpResponseError {
    return new HttpResponseError(makeResponse(body, init));
}

describe('parseHttpError', () => {
    it('passes non-HttpResponseError values through unchanged', async () => {
        const network = new TypeError('fetch failed');
        await expect(parseHttpError(network)).resolves.toBe(network);
    });

    it('maps invalid_argument → InvalidArgumentError with fieldErrors', async () => {
        const error = makeHttpError(
            {
                type: 'https://onenexus.cloud/errors/invalid-argument',
                title: 'Validation failed',
                status: 400,
                detail: 'See errors for details.',
                instance: '/api/CreateTenant',
                code: 'invalid_argument',
                requestId: 'trace-123',
                errors: { tenantId: ['Must match ^[a-z0-9]'], name: ['Required'] },
            },
            { status: 400 },
        );
        const parsed = await parseHttpError(error);
        expect(parsed).toBeInstanceOf(InvalidArgumentError);
        const e = parsed as InvalidArgumentError;
        expect(e.code).toBe('invalid_argument');
        expect(e.status).toBe(400);
        expect(e.detail).toBe('See errors for details.');
        expect(e.problemType).toBe('https://onenexus.cloud/errors/invalid-argument');
        expect(e.requestId).toBe('trace-123');
        expect(e.instance).toBe('/api/CreateTenant');
        expect(e.fieldErrors?.tenantId).toEqual(['Must match ^[a-z0-9]']);
        expect(e.name).toBe('InvalidArgumentError');
        expect(e.message).toBe('See errors for details.');
    });

    it.each([
        ['unauthenticated', 401, UnauthenticatedError],
        ['forbidden', 403, ForbiddenError],
        ['not_found', 404, NotFoundError],
        ['already_exists', 409, AlreadyExistsError],
        ['failed_precondition', 409, FailedPreconditionError],
        ['resource_exhausted', 429, ResourceExhaustedError],
        ['unavailable', 503, UnavailableError],
        ['internal', 500, InternalError],
    ] as const)('maps %s → matching subclass', async (code, status, Ctor) => {
        const error = makeHttpError({ code, status, detail: `${code} happened` }, { status });
        const parsed = await parseHttpError(error);
        expect(parsed).toBeInstanceOf(Ctor);
        expect((parsed as PlatformError).code).toBe(code);
    });

    it.each([
        'https://onenexus.cloud/errors/already-exists',
        'https://api-mlops.onenexus.cloud/problems/already-exists',
    ])('classifies by code independently of the problem namespace: %s', async (type) => {
        const error = makeHttpError(
            { type, code: 'already_exists', status: 409, detail: 'Already exists.' },
            { status: 409 },
        );
        const parsed = await parseHttpError(error);
        expect(parsed).toBeInstanceOf(AlreadyExistsError);
        expect((parsed as AlreadyExistsError).problemType).toBe(type);
    });

    it('falls back to PlatformError for unknown codes', async () => {
        const error = makeHttpError(
            { code: 'something_unexpected', status: 418, detail: 'teapot' },
            { status: 418 },
        );
        const parsed = await parseHttpError(error);
        expect(parsed).toBeInstanceOf(PlatformError);
        expect(parsed).not.toBeInstanceOf(InvalidArgumentError);
        expect((parsed as PlatformError).code).toBe('something_unexpected');
    });

    it('derives code from HTTP status when the body omits it', async () => {
        const error = makeHttpError({ title: 'Not Found' }, { status: 404 });
        const parsed = await parseHttpError(error);
        expect(parsed).toBeInstanceOf(NotFoundError);
        expect((parsed as NotFoundError).code).toBe('not_found');
    });

    it('returns the original HttpResponseError when the response is not JSON', async () => {
        const error = makeHttpError('<html>not json</html>', {
            status: 502,
            contentType: 'text/html',
        });
        const parsed = await parseHttpError(error);
        expect(parsed).toBe(error);
    });

    it('returns the original HttpResponseError when the JSON body is not Problem-Details-shaped', async () => {
        const error = makeHttpError(
            { random: 'object' },
            {
                status: 500,
                contentType: 'application/json',
            },
        );
        const parsed = await parseHttpError(error);
        expect(parsed).toBe(error);
    });

    it('accepts application/json content-type for Problem-Details bodies', async () => {
        const error = makeHttpError(
            { code: 'not_found', status: 404, detail: 'gone' },
            { status: 404, contentType: 'application/json' },
        );
        const parsed = await parseHttpError(error);
        expect(parsed).toBeInstanceOf(NotFoundError);
    });

    it('parseResponseError leaves the original response body readable on non-problem responses', async () => {
        const response = makeResponse('<html>bad gateway</html>', {
            status: 502,
            contentType: 'text/html',
        });
        await expect(parseResponseError(response)).resolves.toBeUndefined();
        await expect(response.text()).resolves.toBe('<html>bad gateway</html>');
    });

    it('does not crash on Object.prototype keys like toString or __proto__ as code', async () => {
        for (const code of ['toString', '__proto__', 'constructor']) {
            const error = makeHttpError({ code, status: 400, detail: 'weird code' }, { status: 400 });
            const parsed = await parseHttpError(error);
            expect(parsed).toBeInstanceOf(PlatformError);
            expect((parsed as PlatformError).code).toBe(code);
        }
    });

    it('handles uppercase Content-Type, 502/504 unavailable fallback, and malformed field types', async () => {
        const error502 = makeHttpError(
            { title: 'Bad Gateway', status: 'not-a-number', errors: 'invalid' },
            { status: 502, contentType: 'APPLICATION/PROBLEM+JSON; charset=UTF-8' },
        );
        const parsed502 = await parseHttpError(error502);
        expect(parsed502).toBeInstanceOf(UnavailableError);
        expect((parsed502 as UnavailableError).status).toBe(502);
        expect((parsed502 as UnavailableError).fieldErrors).toBeUndefined();

        const error504 = makeHttpError({ title: 'Gateway Timeout' }, { status: 504 });
        const parsed504 = await parseHttpError(error504);
        expect(parsed504).toBeInstanceOf(UnavailableError);
    });
});
