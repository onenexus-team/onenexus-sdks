import type { RequestOption } from '@microsoft/kiota-abstractions';
import type { Middleware } from '@microsoft/kiota-http-fetchlibrary';

import { discardBody } from '../internal.js';
import { HttpResponseError, parseResponseError } from './errors.js';

/**
 * Outermost Kiota middleware that translates non-2xx responses into the
 * OneNexus {@link PlatformError} hierarchy (for RFC 9457 Problem Details) or
 * {@link HttpResponseError} (for non-Problem-Details payloads such as proxy
 * HTML pages).
 *
 * Placed outside {@link PlatformTransportMiddleware} so retries complete first
 * and only the final error response is surfaced to callers.
 */
export class ProblemDetailsMiddleware implements Middleware {
    next: Middleware | undefined;

    async execute(
        url: string,
        requestInit: RequestInit,
        requestOptions?: Record<string, RequestOption>,
    ): Promise<Response> {
        if (this.next === undefined) {
            throw new Error('ProblemDetailsMiddleware requires a next middleware.');
        }

        const response = await this.next.execute(url, requestInit, requestOptions);
        if (response.ok) {
            return response;
        }

        const platformError = await parseResponseError(response);
        if (platformError !== undefined) {
            discardBody(response);
            throw platformError;
        }

        throw new HttpResponseError(response);
    }
}
