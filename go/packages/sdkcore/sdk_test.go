package sdkcore_test

import (
	"net/http"
	"net/http/httptest"
	"strings"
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
			name: "https with trailing slashes",
			raw:  "  https://auth.onenexus.cloud///  ",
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
			name: "http ipv6 loopback",
			raw:  "http://[::1]:8081/",
			want: "http://[::1]:8081",
		},
		{
			name: "in-cluster http opted in",
			raw:  "http://llm-gateway.llm.svc.cluster.local:8080/",
			opts: sdkcore.ValidateEndpointOptions{AllowInsecureHTTP: true},
			want: "http://llm-gateway.llm.svc.cluster.local:8080",
		},
		{
			name: "query allowed when opted in",
			raw:  "https://auth.onenexus.cloud/oauth/token?tenant=core",
			opts: sdkcore.ValidateEndpointOptions{AllowQuery: true},
			want: "https://auth.onenexus.cloud/oauth/token?tenant=core",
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

func TestServiceCatalogImmutableAndCaseInsensitive(t *testing.T) {
	t.Parallel()

	base := sdkcore.DefaultServiceCatalog()
	casURL, err := base.Get("CAS")
	if err != nil || casURL != sdkcore.DefaultCASEndpoint {
		t.Fatalf("DefaultServiceCatalog().Get(CAS) = (%q, %v), want (%q, nil)", casURL, err, sdkcore.DefaultCASEndpoint)
	}

	next, err := base.WithOptions("LLM-Gateway", "http://llm-gateway.llm.svc.cluster.local:8080/", sdkcore.ValidateEndpointOptions{
		AllowInsecureHTTP: true,
	})
	if err != nil {
		t.Fatalf("WithOptions unexpected error: %v", err)
	}
	if _, ok := base.Lookup("llm-gateway"); ok {
		t.Fatal("base ServiceCatalog was mutated by WithOptions")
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

	if _, err := sdkcore.New(sdkcore.Options{}, sdkcore.Options{}); err == nil {
		t.Fatal("New accepted multiple Options values")
	}
	if _, err := sdkcore.New(sdkcore.Options{RefreshLeeway: -time.Second}); err == nil {
		t.Fatal("New accepted negative RefreshLeeway")
	}
	if _, err := sdkcore.New(sdkcore.Options{Timeout: -time.Second}); err == nil {
		t.Fatal("New accepted negative Timeout")
	}
	if _, err := sdkcore.New(sdkcore.Options{ConnectTimeout: -time.Second}); err == nil {
		t.Fatal("New accepted negative ConnectTimeout")
	}

	sdk, err := sdkcore.New()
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

func TestSDKResolveEndpointPrecedence(t *testing.T) {
	t.Parallel()

	catalog, err := sdkcore.NewServiceCatalog().With("fallback-svc", "https://fallback.onenexus.cloud")
	if err != nil {
		t.Fatalf("catalog.With failed: %v", err)
	}
	catalog, err = catalog.WithOptions("billing", "http://billing.svc.cluster.local:8080", sdkcore.ValidateEndpointOptions{
		AllowInsecureHTTP: true,
	})
	if err != nil {
		t.Fatalf("catalog.WithOptions failed: %v", err)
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
