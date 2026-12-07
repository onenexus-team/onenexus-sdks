package sdkcore_test

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/cookiejar"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/onenexus-team/onenexus-sdks/go/packages/sdkcore"
)

func TestValidateEndpoint(t *testing.T) {
	t.Parallel()

	validCases := []struct {
		name string
		raw  string
		opts sdkcore.ValidateEndpointOptions
		want string
	}{
		{
			name: "https with trailing slashes and uppercase scheme/host",
			raw:  "  HTTPS://AUTH.ONENEXUS.CLOUD///  ",
			want: "https://auth.onenexus.cloud",
		},
		{
			name: "http localhost",
			raw:  "http://localhost:8080/",
			want: "http://localhost:8080",
		},
		{
			name: "http ipv4 loopback",
			raw:  "http://127.0.0.1:9000",
			want: "http://127.0.0.1:9000",
		},
		{
			name: "http ipv6 loopback with port",
			raw:  "http://[::1]:8081/",
			want: "http://[::1]:8081",
		},
		{
			name: "http ipv6 loopback without port",
			raw:  "http://[::1]/",
			want: "http://[::1]",
		},
		{
			name: "in-cluster http opted in",
			raw:  "http://llm-gateway.llm.svc.cluster.local:8080/",
			opts: sdkcore.ValidateEndpointOptions{AllowInsecureHTTP: true},
			want: "http://llm-gateway.llm.svc.cluster.local:8080",
		},
		{
			name: "query ending in slash preserved when opted in",
			raw:  "https://auth.onenexus.cloud/oauth/token/?next=/",
			opts: sdkcore.ValidateEndpointOptions{AllowQuery: true},
			want: "https://auth.onenexus.cloud/oauth/token?next=/",
		},
	}

	for _, tc := range validCases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got, err := sdkcore.ValidateEndpoint(tc.raw, tc.opts)
			if err != nil {
				t.Fatalf("ValidateEndpoint(%q) unexpected error: %v", tc.raw, err)
			}
			if got != tc.want {
				t.Fatalf("ValidateEndpoint(%q) = %q, want %q", tc.raw, got, tc.want)
			}
		})
	}

	invalidCases := []struct {
		name string
		raw  string
		opts sdkcore.ValidateEndpointOptions
	}{
		{name: "empty", raw: "   "},
		{name: "relative path", raw: "/api/v1"},
		{name: "non-loopback http by default", raw: "http://llm-gateway.llm.svc.cluster.local:8080"},
		{name: "ftp scheme", raw: "ftp://files.onenexus.cloud", opts: sdkcore.ValidateEndpointOptions{AllowInsecureHTTP: true}},
		{name: "userinfo rejected even with allow insecure", raw: "http://user:pass@internal.svc.local", opts: sdkcore.ValidateEndpointOptions{AllowInsecureHTTP: true}},
		{name: "fragment rejected even with allow insecure", raw: "http://internal.svc.local#section", opts: sdkcore.ValidateEndpointOptions{AllowInsecureHTTP: true}},
		{name: "empty trailing fragment rejected", raw: "https://auth.onenexus.cloud#"},
		{name: "query rejected by default", raw: "https://auth.onenexus.cloud/v1?x=1"},
		{name: "empty query rejected by default", raw: "https://auth.onenexus.cloud/v1?"},
		{name: "port zero rejected", raw: "http://localhost:0"},
		{name: "port above 65535 rejected", raw: "http://localhost:70000"},
	}

	for _, tc := range invalidCases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got, err := sdkcore.ValidateEndpoint(tc.raw, tc.opts); err == nil {
				t.Fatalf("ValidateEndpoint(%q) unexpectedly succeeded with %q", tc.raw, got)
			}
		})
	}
}

func TestServiceCatalogImmutableNilSafeAndCaseInsensitive(t *testing.T) {
	t.Parallel()

	// Nil catalog behaves like an empty catalog on With / WithInsecureHTTP / Lookup.
	var nilCatalog *sdkcore.ServiceCatalog
	if _, ok := nilCatalog.Lookup("cas"); ok {
		t.Fatal("nil ServiceCatalog.Lookup unexpectedly returned true")
	}
	fromNil, err := nilCatalog.With("cas", "https://auth.example.com/")
	if err != nil {
		t.Fatalf("nil.With unexpected error: %v", err)
	}
	if got, ok := fromNil.Lookup("CAS"); !ok || got != "https://auth.example.com" {
		t.Fatalf("fromNil.Lookup(CAS) = (%q, %v)", got, ok)
	}
	fromNilHTTP, err := nilCatalog.WithInsecureHTTP("internal", "http://internal.svc.local:8080/")
	if err != nil {
		t.Fatalf("nil.WithInsecureHTTP unexpected error: %v", err)
	}
	if got, ok := fromNilHTTP.Lookup("INTERNAL"); !ok || got != "http://internal.svc.local:8080" {
		t.Fatalf("fromNilHTTP.Lookup(INTERNAL) = (%q, %v)", got, ok)
	}

	base := sdkcore.DefaultServiceCatalog()
	casURL, ok := base.Lookup("CAS")
	if !ok || casURL != sdkcore.DefaultCASEndpoint {
		t.Fatalf("DefaultServiceCatalog().Lookup(CAS) = (%q, %v), want (%q, true)", casURL, ok, sdkcore.DefaultCASEndpoint)
	}

	next, err := base.WithInsecureHTTP("LLM-Gateway", "http://llm-gateway.llm.svc.cluster.local:8080/")
	if err != nil {
		t.Fatalf("WithInsecureHTTP unexpected error: %v", err)
	}
	if _, ok := base.Lookup("llm-gateway"); ok {
		t.Fatal("base ServiceCatalog was mutated by WithInsecureHTTP")
	}
	got, ok := next.Lookup("llm-gateway")
	if !ok || got != "http://llm-gateway.llm.svc.cluster.local:8080" {
		t.Fatalf("next.Lookup(llm-gateway) = (%q, %v)", got, ok)
	}
	if _, err := base.With("internal", "http://internal.svc.cluster.local:8080"); err == nil {
		t.Fatal("With unexpectedly allowed non-loopback http without opt-in")
	}
	if _, err := base.With("   ", "https://example.com"); err == nil {
		t.Fatal("With unexpectedly accepted empty service name")
	}
}

func TestSDKDefaultsAndOptionsValidation(t *testing.T) {
	t.Parallel()

	if _, err := sdkcore.New(sdkcore.Options{RefreshLeeway: -time.Second}); err == nil {
		t.Fatal("New accepted negative RefreshLeeway")
	}
	if _, err := sdkcore.New(sdkcore.Options{Timeout: -time.Second}); err == nil {
		t.Fatal("New accepted negative Timeout")
	}
	if _, err := sdkcore.New(sdkcore.Options{ConnectTimeout: -time.Second}); err == nil {
		t.Fatal("New accepted negative ConnectTimeout")
	}

	sdk, err := sdkcore.New(sdkcore.Options{})
	if err != nil {
		t.Fatalf("New() failed: %v", err)
	}
	defer sdk.CloseIdleConnections()

	if sdk.RefreshLeeway() != sdkcore.DefaultRefreshLeeway {
		t.Fatalf("RefreshLeeway = %v, want %v", sdk.RefreshLeeway(), sdkcore.DefaultRefreshLeeway)
	}
	if sdk.Timeout() != sdkcore.DefaultTimeout {
		t.Fatalf("Timeout = %v, want %v", sdk.Timeout(), sdkcore.DefaultTimeout)
	}

	// Default HTTPClient must NOT automatically follow redirects.
	redirectHits := 0
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/redirect" {
			http.Redirect(w, r, "/target", http.StatusFound)
			return
		}
		redirectHits++
		w.WriteHeader(http.StatusOK)
	}))
	defer server.Close()

	resp, err := sdk.HTTPClient().Get(server.URL + "/redirect")
	if err != nil {
		t.Fatalf("HTTPClient().Get returned error on redirect: %v", err)
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusFound {
		t.Fatalf("status = %d, want %d (must not follow redirects)", resp.StatusCode, http.StatusFound)
	}
	if redirectHits != 0 {
		t.Fatalf("redirect target was hit %d times, want 0", redirectHits)
	}
}

func TestSDKResolveEndpointPrecedenceAndResolveIssuerStrictness(t *testing.T) {
	t.Parallel()

	catalog, err := sdkcore.NewServiceCatalog().With("fallback-svc", "https://fallback.onenexus.cloud")
	if err != nil {
		t.Fatalf("catalog.With failed: %v", err)
	}
	catalog, err = catalog.WithInsecureHTTP("billing", "http://billing.svc.cluster.local:8080")
	if err != nil {
		t.Fatalf("catalog.WithInsecureHTTP failed: %v", err)
	}
	catalog, err = catalog.WithInsecureHTTP("cas", "http://cas.svc.cluster.local:8080")
	if err != nil {
		t.Fatalf("catalog.WithInsecureHTTP(cas) failed: %v", err)
	}

	sdk, err := sdkcore.New(sdkcore.Options{Endpoints: catalog})
	if err != nil {
		t.Fatalf("New failed: %v", err)
	}

	// 1. Explicit wins over catalog.
	got, err := sdk.ResolveEndpoint("billing", sdkcore.ResolveEndpointOptions{
		Explicit:            "http://override.svc.cluster.local:9000/",
		FallbackServiceName: "fallback-svc",
		DefaultEndpoint:     "https://default.onenexus.cloud",
		AllowInsecureHTTP:   true,
	})
	if err != nil || got != "http://override.svc.cluster.local:9000" {
		t.Fatalf("explicit precedence = (%q, %v)", got, err)
	}

	// 2. Service catalog entry wins over fallback and default.
	got, err = sdk.ResolveEndpoint("billing", sdkcore.ResolveEndpointOptions{
		FallbackServiceName: "fallback-svc",
		DefaultEndpoint:     "https://default.onenexus.cloud",
	})
	if err != nil || got != "http://billing.svc.cluster.local:8080" {
		t.Fatalf("service catalog precedence = (%q, %v)", got, err)
	}

	// 3. Fallback service entry wins over default.
	got, err = sdk.ResolveEndpoint("missing", sdkcore.ResolveEndpointOptions{
		FallbackServiceName: "fallback-svc",
		DefaultEndpoint:     "https://default.onenexus.cloud",
	})
	if err != nil || got != "https://fallback.onenexus.cloud" {
		t.Fatalf("fallback precedence = (%q, %v)", got, err)
	}

	// 4. Default endpoint used when neither service nor fallback is configured.
	got, err = sdk.ResolveEndpoint("missing", sdkcore.ResolveEndpointOptions{
		DefaultEndpoint: "https://default.onenexus.cloud/",
	})
	if err != nil || got != "https://default.onenexus.cloud" {
		t.Fatalf("default precedence = (%q, %v)", got, err)
	}

	// 5. Missing everywhere returns error.
	if _, err := sdk.ResolveEndpoint("missing", sdkcore.ResolveEndpointOptions{}); err == nil || !strings.Contains(err.Error(), "missing") {
		t.Fatalf("expected missing service error, got %v", err)
	}

	// 6. ResolveIssuer must NEVER inherit plain-HTTP opt-in from catalog "cas".
	if gotIssuer, err := sdk.ResolveIssuer(""); err == nil {
		t.Fatalf("ResolveIssuer unexpectedly accepted plain-HTTP catalog cas: %q", gotIssuer)
	}
	if gotIssuer, err := sdk.ResolveIssuer("https://auth.onenexus.cloud/"); err != nil || gotIssuer != "https://auth.onenexus.cloud" {
		t.Fatalf("ResolveIssuer(https) = (%q, %v)", gotIssuer, err)
	}
}

type trackingBody struct {
	io.Reader
	closed atomic.Bool
}

func (b *trackingBody) Close() error {
	b.closed.Store(true)
	return nil
}

type failingCreds struct {
	err error
}

func (f failingCreds) Token(context.Context) (sdkcore.AccessToken, error) {
	return sdkcore.AccessToken{}, f.err
}

type recordingRoundTripper struct {
	hits atomic.Int32
	auth atomic.Value
}

func (r *recordingRoundTripper) RoundTrip(req *http.Request) (*http.Response, error) {
	r.hits.Add(1)
	r.auth.Store(req.Header.Get("Authorization"))
	return &http.Response{
		StatusCode: http.StatusOK,
		Body:       io.NopCloser(strings.NewReader("ok")),
		Header:     make(http.Header),
		Request:    req,
	}, nil
}

func TestAuthorizedClientAndTransport(t *testing.T) {
	t.Parallel()

	var gotAuth string
	var gotCookie string
	var targetHits atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/items":
			gotAuth = r.Header.Get("Authorization")
			gotCookie = r.Header.Get("Cookie")
			w.WriteHeader(http.StatusOK)
		case "/redirect":
			http.Redirect(w, r, "/target", http.StatusTemporaryRedirect)
		case "/target":
			targetHits.Add(1)
			w.WriteHeader(http.StatusOK)
		default:
			http.NotFound(w, r)
		}
	}))
	defer server.Close()

	// Caller passes an HTTPClient with default redirect-following and a cookie jar.
	jar, err := cookiejar.New(nil)
	if err != nil {
		t.Fatalf("cookiejar.New failed: %v", err)
	}
	injectedClient := &http.Client{Jar: jar}

	sdk, err := sdkcore.New(sdkcore.Options{HTTPClient: injectedClient})
	if err != nil {
		t.Fatalf("sdkcore.New failed: %v", err)
	}

	creds, err := sdkcore.NewStaticTokenCredentials(sdkcore.AccessToken{
		Value:     "secret-bearer-token",
		ExpiresAt: time.Now().Add(5 * time.Minute),
	}, sdk.Clock(), sdkcore.DefaultRefreshLeeway)
	if err != nil {
		t.Fatalf("NewStaticTokenCredentials failed: %v", err)
	}

	// Rejects nil SDK, nil creds, and unopted non-loopback plain HTTP baseURL.
	var nilSDK *sdkcore.SDK
	if _, err := nilSDK.AuthorizedClient(server.URL, creds); err == nil {
		t.Fatal("nil SDK AuthorizedClient unexpectedly succeeded")
	}
	if _, err := sdk.AuthorizedClient(server.URL, nil); err == nil {
		t.Fatal("AuthorizedClient with nil creds unexpectedly succeeded")
	}
	if _, err := sdk.AuthorizedClient("http://billing.svc.cluster.local:8080", creds); err == nil {
		t.Fatal("AuthorizedClient unexpectedly accepted non-loopback http without catalog opt-in")
	}

	authClient, err := sdk.AuthorizedClient(server.URL, creds)
	if err != nil {
		t.Fatalf("AuthorizedClient failed: %v", err)
	}

	// AuthorizedClient attaches bearer header without mutating caller's request.
	req, err := http.NewRequestWithContext(context.Background(), http.MethodGet, server.URL+"/api/items", nil)
	if err != nil {
		t.Fatalf("NewRequest failed: %v", err)
	}
	resp, err := authClient.Do(req)
	if err != nil {
		t.Fatalf("AuthorizedClient.Do failed: %v", err)
	}
	resp.Body.Close()

	if gotAuth != "Bearer secret-bearer-token" {
		t.Fatalf("server saw Authorization = %q, want %q", gotAuth, "Bearer secret-bearer-token")
	}
	if req.Header.Get("Authorization") != "" {
		t.Fatalf("original request header was mutated: %q", req.Header.Get("Authorization"))
	}
	if gotCookie != "" {
		t.Fatalf("AuthorizedClient unexpectedly sent Cookie header: %q", gotCookie)
	}

	// AuthorizedClient refuses to send bearer credentials to a different origin.
	otherServer := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Errorf("cross-origin server unexpectedly received request with Authorization=%q", r.Header.Get("Authorization"))
		w.WriteHeader(http.StatusOK)
	}))
	defer otherServer.Close()
	if _, err := authClient.Get(otherServer.URL + "/steal"); err == nil || !strings.Contains(err.Error(), "origin") {
		t.Fatalf("cross-origin request err = %v, want origin rejection", err)
	}

	// AuthorizedClient must block redirects even when SDK was given a redirecting client.
	redirResp, err := authClient.Get(server.URL + "/redirect")
	if err != nil {
		t.Fatalf("AuthorizedClient redirect request failed: %v", err)
	}
	redirResp.Body.Close()
	if redirResp.StatusCode != http.StatusTemporaryRedirect {
		t.Fatalf("redirect status = %d, want %d", redirResp.StatusCode, http.StatusTemporaryRedirect)
	}
	if targetHits.Load() != 0 {
		t.Fatalf("AuthorizedClient followed redirect (%d hits)", targetHits.Load())
	}

	// Catalog WithInsecureHTTP opt-in flows into AuthorizedClient for that origin only,
	// and overwriting the catalog entry with HTTPS revokes the opt-in.
	billingHTTP := "http://billing.svc.cluster.local:8080"
	rt := &recordingRoundTripper{}
	optedCatalog, err := sdkcore.NewServiceCatalog().WithInsecureHTTP("billing", billingHTTP)
	if err != nil {
		t.Fatalf("WithInsecureHTTP failed: %v", err)
	}
	optedSDK, err := sdkcore.New(sdkcore.Options{
		HTTPClient: &http.Client{Transport: rt},
		Endpoints:  optedCatalog,
	})
	if err != nil {
		t.Fatalf("sdkcore.New failed: %v", err)
	}
	billingClient, err := optedSDK.AuthorizedClient(billingHTTP, creds)
	if err != nil {
		t.Fatalf("AuthorizedClient(opted-in http) failed: %v", err)
	}
	billingResp, err := billingClient.Get(billingHTTP + "/v1/invoices?limit=10")
	if err != nil {
		t.Fatalf("opted-in HTTP request failed: %v", err)
	}
	billingResp.Body.Close()
	if rt.hits.Load() != 1 || rt.auth.Load() != "Bearer secret-bearer-token" {
		t.Fatalf("opted-in HTTP hits=%d auth=%v", rt.hits.Load(), rt.auth.Load())
	}
	// Still rejects other non-loopback HTTP hosts.
	if _, err := billingClient.Get("http://other.svc.cluster.local:8080/steal"); err == nil {
		t.Fatal("AuthorizedClient unexpectedly sent bearer token to a different in-cluster host")
	}
	// Overwriting catalog entry with HTTPS revokes insecure HTTP opt-in.
	hardenedCatalog, err := optedCatalog.With("billing", "https://billing.onenexus.cloud")
	if err != nil {
		t.Fatalf("catalog.With(https) failed: %v", err)
	}
	hardenedSDK, err := sdkcore.New(sdkcore.Options{Endpoints: hardenedCatalog})
	if err != nil {
		t.Fatalf("sdkcore.New(hardened) failed: %v", err)
	}
	if _, err := hardenedSDK.AuthorizedClient(billingHTTP, creds); err == nil {
		t.Fatal("hardened SDK unexpectedly kept insecure HTTP opt-in after HTTPS overwrite")
	}

	// Transport closes req.Body on credential failure per http.RoundTripper contract.
	boom := errors.New("token mint failed")
	body := &trackingBody{Reader: strings.NewReader("payload")}
	errReq, _ := http.NewRequestWithContext(context.Background(), http.MethodPost, server.URL+"/api/items", body)
	transport := &sdkcore.Transport{BaseURL: server.URL, Credentials: failingCreds{err: boom}}
	if _, err := transport.RoundTrip(errReq); !errors.Is(err, boom) {
		t.Fatalf("Transport.RoundTrip err = %v, want %v", err, boom)
	}
	if !body.closed.Load() {
		t.Fatal("Transport.RoundTrip did not close req.Body on credential error")
	}

	// Transport closes req.Body when Credentials is nil, BaseURL is empty, or origin mismatches.
	for _, tc := range []struct {
		name      string
		transport *sdkcore.Transport
		url       string
	}{
		{name: "nil credentials", transport: &sdkcore.Transport{BaseURL: server.URL}, url: server.URL + "/api/items"},
		{name: "empty BaseURL", transport: &sdkcore.Transport{Credentials: creds}, url: server.URL + "/api/items"},
		{name: "cross-origin", transport: &sdkcore.Transport{BaseURL: server.URL, Credentials: creds}, url: "https://evil.example.com/steal"},
		{name: "scheme downgrade", transport: &sdkcore.Transport{BaseURL: "https://service.example.com", Credentials: creds}, url: "http://service.example.com/api"},
	} {
		tb := &trackingBody{Reader: strings.NewReader("payload")}
		r, _ := http.NewRequestWithContext(context.Background(), http.MethodPost, tc.url, tb)
		if _, err := tc.transport.RoundTrip(r); err == nil {
			t.Fatalf("Transport(%s) unexpectedly succeeded", tc.name)
		}
		if !tb.closed.Load() {
			t.Fatalf("Transport(%s) did not close req.Body on rejection", tc.name)
		}
	}
}

func TestSystemClockSkewObservation(t *testing.T) {
	t.Parallel()

	local := time.Date(2026, 6, 1, 12, 0, 0, 0, time.UTC)
	clock := sdkcore.NewSystemClock(func() time.Time { return local })

	if !clock.Now().Equal(local) {
		t.Fatalf("initial clock.Now() = %v, want %v", clock.Now(), local)
	}

	// Server is 5 minutes ahead of local clock.
	serverTime := local.Add(5 * time.Minute)
	clock.ObserveServerTime(serverTime)
	if !clock.Now().Equal(serverTime) {
		t.Fatalf("adjusted clock.Now() = %v, want %v", clock.Now(), serverTime)
	}

	// Advance local clock by 10s; skew stays +5m.
	local = local.Add(10 * time.Second)
	if !clock.Now().Equal(serverTime.Add(10 * time.Second)) {
		t.Fatalf("advanced clock.Now() = %v, want %v", clock.Now(), serverTime.Add(10*time.Second))
	}
}

// scriptedRoundTripper answers requests with statuses in order and records the
// Authorization header of each request.
type scriptedRoundTripper struct {
	statuses []int
	auths    []string
}

func (s *scriptedRoundTripper) RoundTrip(req *http.Request) (*http.Response, error) {
	s.auths = append(s.auths, req.Header.Get("Authorization"))
	status := s.statuses[0]
	s.statuses = s.statuses[1:]
	return &http.Response{
		StatusCode: status,
		Body:       io.NopCloser(strings.NewReader("")),
		Header:     make(http.Header),
		Request:    req,
	}, nil
}

func TestTransportInvalidatesTokenOn401(t *testing.T) {
	t.Parallel()

	clock := newManualClock(time.Date(2026, 6, 1, 12, 0, 0, 0, time.UTC))
	var mintCalls atomic.Int32
	cache := sdkcore.NewTokenCache(func(context.Context, *sdkcore.TokenGrant) (sdkcore.TokenGrant, error) {
		mintCalls.Add(1)
		return sdkcore.TokenGrant{AccessToken: hourToken(clock, "minted")}, nil
	}, clock, sdkcore.DefaultRefreshLeeway)
	cache.Seed(sdkcore.TokenGrant{AccessToken: hourToken(clock, "seeded")})

	rt := &scriptedRoundTripper{statuses: []int{http.StatusForbidden, http.StatusUnauthorized, http.StatusOK}}
	transport := &sdkcore.Transport{Base: rt, BaseURL: "https://service.example.com", Credentials: cache}
	var got []int
	for range 3 {
		req, err := http.NewRequestWithContext(context.Background(), http.MethodGet, "https://service.example.com/v1/items", nil)
		if err != nil {
			t.Fatalf("NewRequest failed: %v", err)
		}
		resp, err := transport.RoundTrip(req)
		if err != nil {
			t.Fatalf("RoundTrip failed: %v", err)
		}
		resp.Body.Close()
		got = append(got, resp.StatusCode)
	}

	// A 403 keeps the token. A 401 is returned to the caller without a retry,
	// and the next request carries a new token.
	wantAuths := []string{"Bearer seeded", "Bearer seeded", "Bearer minted"}
	if strings.Join(rt.auths, ",") != strings.Join(wantAuths, ",") {
		t.Fatalf("Authorization headers = %v, want %v", rt.auths, wantAuths)
	}
	if got[1] != http.StatusUnauthorized || mintCalls.Load() != 1 {
		t.Fatalf("statuses = %v with mintCalls=%d, want the 401 returned and 1 mint", got, mintCalls.Load())
	}
}
