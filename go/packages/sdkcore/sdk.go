package sdkcore

import (
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"strconv"
	"strings"
	"sync/atomic"
	"time"
)

const (
	// CASServiceName is the canonical ServiceCatalog key for the Central Auth Service.
	CASServiceName = "cas"
	// DefaultCASEndpoint is the default production endpoint for the Central Auth Service.
	DefaultCASEndpoint = "https://auth.onenexus.cloud"
	// DefaultRefreshLeeway is the default window before token expiry at which credentials refresh.
	DefaultRefreshLeeway = 30 * time.Second
	// DefaultTimeout is the default logical timeout for OIDC discovery and token exchanges.
	DefaultTimeout = 30 * time.Second
	// DefaultConnectTimeout is the default TCP dial timeout on SDK-owned HTTP transports.
	DefaultConnectTimeout = 10 * time.Second
)

// Clock supplies the current UTC time, adjusted for server clock skew observed
// from HTTP Date headers.
type Clock interface {
	Now() time.Time
	ObserveServerTime(serverTime time.Time)
}

// SystemClock tracks server clock offset relative to a local clock source.
type SystemClock struct {
	now         func() time.Time
	offsetNanos atomic.Int64
}

// NewSystemClock returns a Clock backed by nowFn (or time.Now when nil).
func NewSystemClock(nowFn func() time.Time) *SystemClock {
	if nowFn == nil {
		nowFn = time.Now
	}
	return &SystemClock{now: nowFn}
}

// Now returns the current UTC time adjusted by the most recently observed server clock skew.
func (c *SystemClock) Now() time.Time {
	return c.now().UTC().Add(time.Duration(c.offsetNanos.Load()))
}

// ObserveServerTime updates the stored offset between serverTime and the local clock.
func (c *SystemClock) ObserveServerTime(serverTime time.Time) {
	if serverTime.IsZero() {
		return
	}
	offset := serverTime.UTC().Sub(c.now().UTC())
	c.offsetNanos.Store(int64(offset))
}

// ValidateEndpointOptions controls URL validation in ValidateEndpoint and ServiceCatalog.
type ValidateEndpointOptions struct {
	// AllowInsecureHTTP allows non-loopback http:// URLs. Enable only for
	// trusted in-cluster internal endpoints.
	AllowInsecureHTTP bool
	// AllowQuery allows a query string on the URL. Defaults to false for service endpoints.
	AllowQuery bool
}

// ValidateEndpoint validates and canonicalizes an SDK endpoint URL.
//
// By default, only absolute https:// URLs and loopback http:// URLs
// (localhost, 127.0.0.0/8, ::1) are accepted. Embedded userinfo, URL fragments,
// and (unless AllowQuery is true) query strings are always rejected. Trailing
// slashes are stripped.
func ValidateEndpoint(raw string, opts ValidateEndpointOptions) (string, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return "", errors.New("sdkcore: endpoint must be a non-empty URL")
	}
	parsed, err := url.Parse(trimmed)
	if err != nil || !parsed.IsAbs() || parsed.Host == "" {
		return "", fmt.Errorf("sdkcore: endpoint must be an absolute URL")
	}
	scheme := strings.ToLower(parsed.Scheme)
	host := strings.ToLower(parsed.Hostname())
	if host == "" {
		return "", errors.New("sdkcore: endpoint must include a host")
	}
	if port := parsed.Port(); port != "" {
		portNum, err := strconv.Atoi(port)
		if err != nil || portNum < 1 || portNum > 65535 {
			return "", fmt.Errorf("sdkcore: endpoint has an invalid port %q", port)
		}
	}
	switch scheme {
	case "https":
		// Always allowed.
	case "http":
		if !opts.AllowInsecureHTTP && !isLoopbackHost(host) {
			return "", errors.New("sdkcore: endpoint must use https:// unless targeting a loopback host")
		}
	default:
		return "", fmt.Errorf("sdkcore: unsupported endpoint scheme %q", scheme)
	}
	if parsed.User != nil {
		return "", errors.New("sdkcore: endpoint must not contain userinfo credentials")
	}
	if parsed.Fragment != "" {
		return "", errors.New("sdkcore: endpoint must not contain a URL fragment")
	}
	if !opts.AllowQuery && (parsed.RawQuery != "" || parsed.ForceQuery) {
		return "", errors.New("sdkcore: endpoint must not contain a query string")
	}
	return strings.TrimRight(trimmed, "/"), nil
}

func isLoopbackHost(host string) bool {
	if host == "localhost" {
		return true
	}
	addr, err := netip.ParseAddr(host)
	if err != nil {
		return false
	}
	return addr.IsLoopback()
}

// ServiceCatalog is an immutable, case-insensitive registry mapping OneNexus
// service names to validated base endpoint URLs.
type ServiceCatalog struct {
	entries map[string]string
}

// NewServiceCatalog returns an empty ServiceCatalog.
func NewServiceCatalog() *ServiceCatalog {
	return &ServiceCatalog{entries: map[string]string{}}
}

// DefaultServiceCatalog returns a ServiceCatalog seeded with the default CAS endpoint.
func DefaultServiceCatalog() *ServiceCatalog {
	return &ServiceCatalog{
		entries: map[string]string{
			CASServiceName: DefaultCASEndpoint,
		},
	}
}

// With returns a new ServiceCatalog with serviceName mapped to endpoint using
// default strict HTTPS/loopback validation.
func (c *ServiceCatalog) With(serviceName, endpoint string) (*ServiceCatalog, error) {
	return c.WithOptions(serviceName, endpoint, ValidateEndpointOptions{})
}

// WithOptions returns a new ServiceCatalog with serviceName mapped to endpoint
// validated according to opts.
func (c *ServiceCatalog) WithOptions(serviceName, endpoint string, opts ValidateEndpointOptions) (*ServiceCatalog, error) {
	key, err := normalizeServiceName(serviceName)
	if err != nil {
		return nil, err
	}
	validated, err := ValidateEndpoint(endpoint, ValidateEndpointOptions{
		AllowInsecureHTTP: opts.AllowInsecureHTTP,
		AllowQuery:        false,
	})
	if err != nil {
		return nil, fmt.Errorf("service %q: %w", serviceName, err)
	}
	next := make(map[string]string, len(c.entries)+1)
	for k, v := range c.entries {
		next[k] = v
	}
	next[key] = validated
	return &ServiceCatalog{entries: next}, nil
}

// Lookup returns the configured endpoint for serviceName, case-insensitively.
func (c *ServiceCatalog) Lookup(serviceName string) (string, bool) {
	if c == nil {
		return "", false
	}
	key := strings.ToLower(strings.TrimSpace(serviceName))
	if key == "" {
		return "", false
	}
	val, ok := c.entries[key]
	return val, ok
}

// Get returns the configured endpoint for serviceName or an error if absent.
func (c *ServiceCatalog) Get(serviceName string) (string, error) {
	endpoint, ok := c.Lookup(serviceName)
	if !ok {
		return "", fmt.Errorf("sdkcore: no endpoint configured for service %q", serviceName)
	}
	return endpoint, nil
}

// ResolveEndpointOptions configures endpoint resolution on SDK.ResolveEndpoint.
type ResolveEndpointOptions struct {
	Explicit            string
	FallbackServiceName string
	DefaultEndpoint     string
	AllowInsecureHTTP   bool
}

// Options configures a new SDK instance. Every field is optional.
type Options struct {
	// HTTPClient is an optional caller-owned HTTP client shared by OIDC calls
	// and downstream service clients. When nil, SDK creates a default client
	// with redirects disabled and a bounded dial timeout.
	HTTPClient *http.Client
	// Endpoints is the service endpoint catalog. Defaults to DefaultServiceCatalog().
	Endpoints *ServiceCatalog
	// Clock supplies server-adjusted time. Defaults to NewSystemClock(nil).
	Clock Clock
	// RefreshLeeway is the proactive token refresh window before expiry.
	// Zero defaults to DefaultRefreshLeeway.
	RefreshLeeway time.Duration
	// Timeout is the logical per-operation timeout for OIDC discovery and token exchanges.
	// Zero defaults to DefaultTimeout.
	Timeout time.Duration
	// ConnectTimeout is the TCP dial timeout used when SDK creates its own HTTPClient.
	// Zero defaults to DefaultConnectTimeout.
	ConnectTimeout time.Duration
}

// SDK owns shared HTTP transport resources, server clock-skew state, and
// service endpoint resolution for OneNexus service clients and credentials.
type SDK struct {
	httpClient     *http.Client
	ownsHTTPClient bool
	endpoints      *ServiceCatalog
	clock          Clock
	refreshLeeway  time.Duration
	timeout        time.Duration
}

// New constructs an SDK instance using default options or the single supplied Options value.
func New(opts ...Options) (*SDK, error) {
	if len(opts) > 1 {
		return nil, errors.New("sdkcore: New accepts at most one Options value")
	}
	var cfg Options
	if len(opts) == 1 {
		cfg = opts[0]
	}
	if cfg.RefreshLeeway < 0 {
		return nil, errors.New("sdkcore: RefreshLeeway must not be negative")
	}
	if cfg.Timeout < 0 {
		return nil, errors.New("sdkcore: Timeout must not be negative")
	}
	if cfg.ConnectTimeout < 0 {
		return nil, errors.New("sdkcore: ConnectTimeout must not be negative")
	}

	refreshLeeway := cfg.RefreshLeeway
	if refreshLeeway == 0 {
		refreshLeeway = DefaultRefreshLeeway
	}
	timeout := cfg.Timeout
	if timeout == 0 {
		timeout = DefaultTimeout
	}
	connectTimeout := cfg.ConnectTimeout
	if connectTimeout == 0 {
		connectTimeout = DefaultConnectTimeout
	}

	endpoints := cfg.Endpoints
	if endpoints == nil {
		endpoints = DefaultServiceCatalog()
	}
	clock := cfg.Clock
	if clock == nil {
		clock = NewSystemClock(nil)
	}

	httpClient := cfg.HTTPClient
	ownsHTTP := false
	if httpClient == nil {
		httpClient = NewDefaultHTTPClient(connectTimeout)
		ownsHTTP = true
	}

	return &SDK{
		httpClient:     httpClient,
		ownsHTTPClient: ownsHTTP,
		endpoints:      endpoints,
		clock:          clock,
		refreshLeeway:  refreshLeeway,
		timeout:        timeout,
	}, nil
}

// NewDefaultHTTPClient returns an *http.Client with SDK defaults: automatic
// redirects disabled, cloned http.DefaultTransport, and bounded dial timeout.
func NewDefaultHTTPClient(connectTimeout time.Duration) *http.Client {
	if connectTimeout <= 0 {
		connectTimeout = DefaultConnectTimeout
	}
	var transport *http.Transport
	if base, ok := http.DefaultTransport.(*http.Transport); ok {
		transport = base.Clone()
	} else {
		transport = &http.Transport{}
	}
	dialer := &net.Dialer{
		Timeout:   connectTimeout,
		KeepAlive: 30 * time.Second,
	}
	transport.DialContext = dialer.DialContext
	return &http.Client{
		Transport: transport,
		CheckRedirect: func(*http.Request, []*http.Request) error {
			return http.ErrUseLastResponse
		},
	}
}

// HTTPClient returns the shared *http.Client configured on this SDK instance.
func (s *SDK) HTTPClient() *http.Client { return s.httpClient }

// Endpoints returns the configured ServiceCatalog.
func (s *SDK) Endpoints() *ServiceCatalog { return s.endpoints }

// Clock returns the server-adjusted Clock shared across clients and credentials.
func (s *SDK) Clock() Clock { return s.clock }

// RefreshLeeway returns the default proactive token refresh window.
func (s *SDK) RefreshLeeway() time.Duration { return s.refreshLeeway }

// Timeout returns the default logical timeout for OIDC requests.
func (s *SDK) Timeout() time.Duration { return s.timeout }

// CloseIdleConnections closes idle connections on an SDK-owned HTTP transport.
// Caller-supplied HTTP clients are left untouched.
func (s *SDK) CloseIdleConnections() {
	if s.ownsHTTPClient && s.httpClient != nil {
		s.httpClient.CloseIdleConnections()
	}
}

// ResolveEndpoint resolves a service endpoint using standard precedence:
// 1. opts.Explicit
// 2. SDK catalog entry for serviceName
// 3. SDK catalog entry for opts.FallbackServiceName
// 4. opts.DefaultEndpoint
// 5. Error
func (s *SDK) ResolveEndpoint(serviceName string, opts ResolveEndpointOptions) (string, error) {
	if _, err := normalizeServiceName(serviceName); err != nil {
		return "", err
	}
	validation := ValidateEndpointOptions{
		AllowInsecureHTTP: opts.AllowInsecureHTTP,
		AllowQuery:        false,
	}
	if opts.Explicit != "" {
		return ValidateEndpoint(opts.Explicit, validation)
	}
	if configured, ok := s.endpoints.Lookup(serviceName); ok {
		return configured, nil
	}
	if opts.FallbackServiceName != "" {
		if configured, ok := s.endpoints.Lookup(opts.FallbackServiceName); ok {
			return configured, nil
		}
	}
	if opts.DefaultEndpoint != "" {
		return ValidateEndpoint(opts.DefaultEndpoint, validation)
	}
	return "", fmt.Errorf("sdkcore: no endpoint configured for service %q", serviceName)
}

// ResolveIssuer resolves the OIDC issuer URL from explicit, else the "cas"
// catalog entry, else DefaultCASEndpoint.
func (s *SDK) ResolveIssuer(explicit string) (string, error) {
	return s.ResolveEndpoint(CASServiceName, ResolveEndpointOptions{
		Explicit:        explicit,
		DefaultEndpoint: DefaultCASEndpoint,
	})
}

func normalizeServiceName(serviceName string) (string, error) {
	key := strings.ToLower(strings.TrimSpace(serviceName))
	if key == "" {
		return "", errors.New("sdkcore: service name must not be empty")
	}
	return key, nil
}
