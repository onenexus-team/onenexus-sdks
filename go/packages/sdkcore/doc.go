// Package sdkcore provides the shared Layer 1 primitives for Go clients talking
// to OneNexus services: a shared HTTP client with safe defaults (no automatic
// redirects, bounded connect timeouts), a bearer-token Transport and
// AuthorizedClient helper, an immutable service endpoint catalog, server
// clock-skew tracking, a single-flight token cache, and standard CAS
// credentials (token grant, private_key_jwt, workload identity).
//
// This module depends exclusively on the Go standard library.
package sdkcore
