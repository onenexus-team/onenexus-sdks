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

// ValidateEndpointOptions controls URL validation in ValidateEndpoint.
type ValidateEndpointOptions struct {
	// AllowInsecureHTTP allows non-loopback http:// URLs. Enable only for
	// trusted in-cluster internal endpoints.
	AllowInsecureHTTP bool
	// AllowQuery allows a query string on the URL. Defaults to false for service endpoints.
	AllowQuery bool
}

// ValidateEndpoint validates and canonicalizes an SDK service base URL.
//
// By default, only absolute https:// URLs and loopback http:// URLs
// (localhost, 127.0.0.0/8, ::1) are accepted. Embedded userinfo, URL fragments,
// and (unless AllowQuery is true) query strings are always rejected. Scheme and
// host are lowercased and trailing slashes on the path are stripped without
// modifying any query string.
func ValidateEndpoint(raw string, opts ValidateEndpointOptions) (string, error) {
	_, parsed, err := parseValidatedEndpoint(raw, opts)
	if err != nil {
		return "", err
	}
	scheme := strings.ToLower(parsed.Scheme)
	host := strings.ToLower(parsed.Hostname())
	port := parsed.Port()
	parsed.Scheme = scheme
	if port != "" {
		parsed.Host = net.JoinHostPort(host, port)
	} else if strings.Contains(host, ":") {
		parsed.Host = "[" + host + "]"
	} else {
		parsed.Host = host
	}
	parsed.Path = strings.TrimRight(parsed.Path, "/")
	parsed.RawPath = strings.TrimRight(parsed.RawPath, "/")
	return parsed.String(), nil
}

// validateEndpointVerbatim validates raw against opts without lowercasing or
// stripping trailing path slashes (required for exact OIDC token endpoints and
// verbatim issuer identifiers).
func validateEndpointVerbatim(raw string, opts ValidateEndpointOptions) (string, error) {
	trimmed, _, err := parseValidatedEndpoint(raw, opts)
	if err != nil {
		return "", err
	}
	return trimmed, nil
}

func parseValidatedEndpoint(raw string, opts ValidateEndpointOptions) (string, *url.URL, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return "", nil, errors.New("sdkcore: endpoint must be a non-empty URL")
	}
	if strings.Contains(trimmed, "#") {
		return "", nil, errors.New("sdkcore: endpoint must not contain a URL fragment")
	}
	parsed, err := url.Parse(trimmed)
	if err != nil || !parsed.IsAbs() || parsed.Host == "" {
		return "", nil, errors.New("sdkcore: endpoint must be an absolute URL")
	}
	scheme := strings.ToLower(parsed.Scheme)
	host := strings.ToLower(parsed.Hostname())
	if host == "" {
		return "", nil, errors.New("sdkcore: endpoint must include a host")
	}
	port := parsed.Port()
	if port != "" {
		portNum, err := strconv.Atoi(port)
		if err != nil || portNum < 1 || portNum > 65535 {
			return "", nil, fmt.Errorf("sdkcore: endpoint has an invalid port %q", port)
		}
	}
	switch scheme {
	case "https":
		// Always allowed.
	case "http":
		if !opts.AllowInsecureHTTP && !isLoopbackHost(host) {
			return "", nil, errors.New("sdkcore: endpoint must use https:// unless targeting a loopback host")
		}
	default:
		return "", nil, fmt.Errorf("sdkcore: unsupported endpoint scheme %q", scheme)
	}
	if parsed.User != nil {
		return "", nil, errors.New("sdkcore: endpoint must not contain userinfo credentials")
	}
	if parsed.Fragment != "" {
		return "", nil, errors.New("sdkcore: endpoint must not contain a URL fragment")
	}
	if !opts.AllowQuery && (parsed.RawQuery != "" || parsed.ForceQuery) {
		return "", nil, errors.New("sdkcore: endpoint must not contain a query string")
	}
	return trimmed, parsed, nil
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
	entries          map[string]string
	insecureServices map[string]struct{}
}

// NewServiceCatalog returns an empty ServiceCatalog.
func NewServiceCatalog() *ServiceCatalog {
	return &ServiceCatalog{
		entries:          map[string]string{},
		insecureServices: map[string]struct{}{},
	}
}

// DefaultServiceCatalog returns a ServiceCatalog seeded with the default CAS endpoint.
func DefaultServiceCatalog() *ServiceCatalog {
	return &ServiceCatalog{
		entries: map[string]string{
			CASServiceName: DefaultCASEndpoint,
		},
		insecureServices: map[string]struct{}{},
	}
}

// With returns a new ServiceCatalog with serviceName mapped to endpoint using
// strict HTTPS/loopback validation. Calling With on a nil catalog starts from
// an empty catalog.
func (c *ServiceCatalog) With(serviceName, endpoint string) (*ServiceCatalog, error) {
	return c.withEndpoint(serviceName, endpoint, false)
}

// WithInsecureHTTP returns a new ServiceCatalog with serviceName mapped to
// endpoint, explicitly allowing non-loopback http:// URLs for trusted
// in-cluster services. Calling WithInsecureHTTP on a nil catalog starts from an
// empty catalog.
func (c *ServiceCatalog) WithInsecureHTTP(serviceName, endpoint string) (*ServiceCatalog, error) {
	return c.withEndpoint(serviceName, endpoint, true)
}

func (c *ServiceCatalog) withEndpoint(serviceName, endpoint string, allowInsecureHTTP bool) (*ServiceCatalog, error) {
	key, err := normalizeServiceName(serviceName)
	if err != nil {
		return nil, err
	}
	validated, err := ValidateEndpoint(endpoint, ValidateEndpointOptions{
		AllowInsecureHTTP: allowInsecureHTTP,
		AllowQuery:        false,
	})
	if err != nil {
		return nil, fmt.Errorf("service %q: %w", serviceName, err)
	}
	existingLen := 0
	existingInsecureLen := 0
	if c != nil {
		existingLen = len(c.entries)
		existingInsecureLen = len(c.insecureServices)
	}
	next := make(map[string]string, existingLen+1)
	nextInsecure := make(map[string]struct{}, existingInsecureLen+1)
	if c != nil {
		for k, v := range c.entries {
			next[k] = v
		}
		for k := range c.insecureServices {
			nextInsecure[k] = struct{}{}
		}
	}
	next[key] = validated
	parsed, _ := url.Parse(validated)
	if allowInsecureHTTP && parsed != nil && parsed.Scheme == "http" && !isLoopbackHost(parsed.Hostname()) {
		nextInsecure[key] = struct{}{}
	} else {
		delete(nextInsecure, key)
	}
	return &ServiceCatalog{entries: next, insecureServices: nextInsecure}, nil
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

func (c *ServiceCatalog) allowsInsecure(target *url.URL) bool {
	if c == nil || len(c.insecureServices) == 0 || target == nil || !target.IsAbs() {
		return false
	}
	for serviceName := range c.insecureServices {
		configured, ok := c.entries[serviceName]
		if !ok {
			continue
		}
		parsed, err := url.Parse(configured)
		if err == nil && sameOrigin(parsed, target) {
			return true
		}
	}
	return false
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

// New constructs an SDK instance using opts. Pass Options{} for defaults.
func New(opts Options) (*SDK, error) {
	if opts.RefreshLeeway < 0 {
		return nil, errors.New("sdkcore: RefreshLeeway must not be negative")
	}
	if opts.Timeout < 0 {
		return nil, errors.New("sdkcore: Timeout must not be negative")
	}
	if opts.ConnectTimeout < 0 {
		return nil, errors.New("sdkcore: ConnectTimeout must not be negative")
	}

	refreshLeeway := opts.RefreshLeeway
	if refreshLeeway == 0 {
		refreshLeeway = DefaultRefreshLeeway
	}
	timeout := opts.Timeout
	if timeout == 0 {
		timeout = DefaultTimeout
	}
	connectTimeout := opts.ConnectTimeout
	if connectTimeout == 0 {
		connectTimeout = DefaultConnectTimeout
	}

	endpoints := opts.Endpoints
	if endpoints == nil {
		endpoints = DefaultServiceCatalog()
	}
	clock := opts.Clock
	if clock == nil {
		clock = NewSystemClock(nil)
	}

	httpClient := opts.HTTPClient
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

func noRedirect(*http.Request, []*http.Request) error {
	return http.ErrUseLastResponse
}

func safeHTTPClient(base *http.Client) *http.Client {
	if base == nil {
		return NewDefaultHTTPClient(DefaultConnectTimeout)
	}
	copied := *base
	copied.CheckRedirect = noRedirect
	copied.Jar = nil
	return &copied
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
		Transport:     transport,
		CheckRedirect: noRedirect,
	}
}

// Transport is an http.RoundTripper that validates request origin and scheme
// against BaseURL before attaching bearer tokens from Credentials without
// mutating caller requests.
type Transport struct {
	// Base is the underlying RoundTripper. When nil, http.DefaultTransport is used.
	Base http.RoundTripper
	// BaseURL binds outgoing requests to a single validated origin so bearer
	// tokens cannot be sent to unintended hosts or downgraded schemes.
	BaseURL string
	// AllowInsecureHTTP permits non-loopback http:// for BaseURL and requests
	// matching its origin. Enable only for trusted in-cluster endpoints.
	AllowInsecureHTTP bool
	// Credentials supplies bearer tokens for outgoing requests.
	Credentials Credentials
}

// RoundTrip validates the request URL against BaseURL, acquires a bearer token
// from Credentials, clones req, sets the Authorization header, and delegates to
// Base. On a 401 response it invalidates the token it attached when Credentials
// implements Invalidator, so the next request carries a new token; it does not
// retry the request itself.
func (t *Transport) RoundTrip(req *http.Request) (*http.Response, error) {
	closeBody := func() {
		if req != nil && req.Body != nil {
			_ = req.Body.Close()
		}
	}
	if req == nil || req.URL == nil {
		closeBody()
		return nil, errors.New("sdkcore: request and request URL must not be nil")
	}
	if t.Credentials == nil {
		closeBody()
		return nil, errors.New("sdkcore: Transport requires non-nil Credentials")
	}
	if strings.TrimSpace(t.BaseURL) == "" {
		closeBody()
		return nil, errors.New("sdkcore: Transport requires non-empty BaseURL")
	}
	_, baseParsed, err := parseValidatedEndpoint(t.BaseURL, ValidateEndpointOptions{
		AllowInsecureHTTP: t.AllowInsecureHTTP,
		AllowQuery:        false,
	})
	if err != nil {
		closeBody()
		return nil, fmt.Errorf("sdkcore: invalid Transport BaseURL: %w", err)
	}
	_, reqParsed, err := parseValidatedEndpoint(req.URL.String(), ValidateEndpointOptions{
		AllowInsecureHTTP: t.AllowInsecureHTTP,
		AllowQuery:        true,
	})
	if err != nil {
		closeBody()
		return nil, fmt.Errorf("sdkcore: invalid request URL: %w", err)
	}
	if !sameOrigin(reqParsed, baseParsed) {
		closeBody()
		return nil, errors.New("sdkcore: refusing to send bearer credentials to an origin different from BaseURL")
	}
	token, err := t.Credentials.Token(req.Context())
	if err != nil {
		closeBody()
		return nil, err
	}
	cloned := req.Clone(req.Context())
	cloned.Header.Set("Authorization", token.AuthorizationHeader())
	base := t.Base
	if base == nil {
		base = http.DefaultTransport
	}
	resp, err := base.RoundTrip(cloned)
	if err == nil && resp != nil && resp.StatusCode == http.StatusUnauthorized {
		if invalidator, ok := t.Credentials.(Invalidator); ok {
			invalidator.Invalidate(token)
		}
	}
	return resp, err
}

// AuthorizedClient returns a shallow copy of the SDK's HTTP client bound to
// baseURL and wrapped with Transport so every outgoing request targeting
// baseURL's origin carries a bearer token from creds.
//
// baseURL is validated strictly (HTTPS or loopback HTTP) unless its origin was
// explicitly opted into plain HTTP via ServiceCatalog.WithInsecureHTTP on this
// SDK's Endpoints catalog. Automatic redirects are disabled and cookies are
// cleared on the returned client so bearer tokens cannot leak across origins on
// 3xx responses.
func (s *SDK) AuthorizedClient(baseURL string, creds Credentials) (*http.Client, error) {
	if s == nil {
		return nil, errors.New("sdkcore: SDK must not be nil")
	}
	if creds == nil {
		return nil, errors.New("sdkcore: AuthorizedClient requires non-nil Credentials")
	}
	allowInsecure := false
	if parsed, err := url.Parse(strings.TrimSpace(baseURL)); err == nil && parsed.IsAbs() {
		allowInsecure = s.endpoints.allowsInsecure(parsed)
	}
	validatedBase, err := ValidateEndpoint(baseURL, ValidateEndpointOptions{
		AllowInsecureHTTP: allowInsecure,
		AllowQuery:        false,
	})
	if err != nil {
		return nil, fmt.Errorf("baseURL: %w", err)
	}
	client := safeHTTPClient(s.httpClient)
	client.Transport = &Transport{
		Base:              client.Transport,
		BaseURL:           validatedBase,
		AllowInsecureHTTP: allowInsecure,
		Credentials:       creds,
	}
	return client, nil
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
// catalog entry, else DefaultCASEndpoint. The resolved issuer is always
// validated strictly (HTTPS or loopback HTTP only); a plain-HTTP catalog entry
// for "cas" is rejected here.
func (s *SDK) ResolveIssuer(explicit string) (string, error) {
	candidate := strings.TrimSpace(explicit)
	if candidate == "" && s != nil {
		if configured, ok := s.endpoints.Lookup(CASServiceName); ok {
			candidate = configured
		}
	}
	if candidate == "" {
		candidate = DefaultCASEndpoint
	}
	return ValidateEndpoint(candidate, ValidateEndpointOptions{
		AllowInsecureHTTP: false,
		AllowQuery:        false,
	})
}

func normalizeServiceName(serviceName string) (string, error) {
	key := strings.ToLower(strings.TrimSpace(serviceName))
	if key == "" {
		return "", errors.New("sdkcore: service name must not be empty")
	}
	return key, nil
}
