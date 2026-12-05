package sdkcore

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"time"
)

const (
	maxOIDCResponseBytes   = 1 << 20 // 1 MiB
	maxErrorDescriptionLen = 256
	maxExpiresInSeconds    = 365 * 24 * 3600 // 1 year cap prevents time.Duration overflow
)

// OIDCOptions configures OIDC discovery and token requests for a credential.
type OIDCOptions struct {
	// Issuer is the CAS OIDC issuer URL. Omit to resolve from SDK.Endpoints ("cas")
	// or DefaultCASEndpoint.
	Issuer string
	// TokenEndpoint skips OIDC discovery when explicitly configured.
	TokenEndpoint string
	// ClientID is the registered OAuth client identifier.
	ClientID string
	// Audience is the optional target audience requested for the resulting access token.
	Audience string
	// Scopes are optional OAuth scopes requested for the resulting access token.
	Scopes []string
	// AllowInsecureHTTP permits non-loopback http:// issuer/token endpoints
	// when explicitly opted in for trusted in-cluster traffic.
	AllowInsecureHTTP bool
}

type oidcClient struct {
	sdk        *SDK
	httpClient *http.Client
	options    OIDCOptions
	issuer     string
	issuerURL  *url.URL

	mu               sync.Mutex
	tokenEndpoint    string
	discoveredIssuer string
}

func newOIDCClient(sdk *SDK, opts OIDCOptions) (*oidcClient, error) {
	if sdk == nil {
		return nil, errors.New("sdkcore: SDK must not be nil")
	}

	candidate := strings.TrimSpace(opts.Issuer)
	if candidate == "" {
		if configured, ok := sdk.endpoints.Lookup(CASServiceName); ok {
			candidate = configured
		}
	}
	if candidate == "" {
		candidate = DefaultCASEndpoint
	}
	// Always validate the resolved issuer against opts.AllowInsecureHTTP so a
	// plain-HTTP catalog entry cannot silently bypass OIDC HTTPS enforcement.
	issuer, err := ValidateEndpoint(candidate, ValidateEndpointOptions{
		AllowInsecureHTTP: opts.AllowInsecureHTTP,
		AllowQuery:        false,
	})
	if err != nil {
		return nil, fmt.Errorf("issuer: %w", err)
	}
	issuerURL, err := url.Parse(issuer)
	if err != nil {
		return nil, fmt.Errorf("issuer: %w", err)
	}

	var tokenEndpoint string
	if strings.TrimSpace(opts.TokenEndpoint) != "" {
		tokenEndpoint, err = ValidateEndpoint(opts.TokenEndpoint, ValidateEndpointOptions{
			AllowInsecureHTTP: opts.AllowInsecureHTTP,
			AllowQuery:        true,
		})
		if err != nil {
			return nil, fmt.Errorf("token_endpoint: %w", err)
		}
	}

	// Copy Scopes defensively so later caller slice mutations do not affect requests.
	if len(opts.Scopes) > 0 {
		opts.Scopes = append([]string(nil), opts.Scopes...)
	}

	return &oidcClient{
		sdk:           sdk,
		httpClient:    safeHTTPClient(sdk.httpClient),
		options:       opts,
		issuer:        issuer,
		issuerURL:     issuerURL,
		tokenEndpoint: tokenEndpoint,
	}, nil
}

func (c *oidcClient) withTimeout(ctx context.Context) (context.Context, context.CancelFunc) {
	if c.sdk.timeout > 0 {
		return context.WithTimeout(ctx, c.sdk.timeout)
	}
	return ctx, func() {}
}

func (c *oidcClient) audienceIssuer() string {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.discoveredIssuer != "" {
		return c.discoveredIssuer
	}
	return c.issuer
}

func (c *oidcClient) discoverTokenEndpoint(ctx context.Context) (string, error) {
	c.mu.Lock()
	cached := c.tokenEndpoint
	c.mu.Unlock()
	if cached != "" {
		return cached, nil
	}

	discoveryURL := strings.TrimRight(c.issuer, "/") + "/.well-known/openid-configuration"
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, discoveryURL, nil)
	if err != nil {
		return "", fmt.Errorf("sdkcore: build discovery request: %w", err)
	}
	req.Header.Set("Accept", "application/json")

	resp, err := c.httpClient.Do(req)
	if err != nil {
		return "", fmt.Errorf("sdkcore: OIDC discovery request failed: %w", err)
	}
	defer resp.Body.Close()
	c.observeDate(resp)

	body, err := readBoundedBody(resp.Body)
	if err != nil {
		return "", fmt.Errorf("sdkcore: read discovery response: %w", err)
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		code, desc := extractOAuthError(resp.Header.Get("Content-Type"), body)
		return "", &OIDCError{
			StatusCode:  resp.StatusCode,
			Code:        code,
			Description: desc,
		}
	}

	var meta struct {
		Issuer        string `json:"issuer"`
		TokenEndpoint string `json:"token_endpoint"`
	}
	if err := json.Unmarshal(body, &meta); err != nil {
		return "", fmt.Errorf("sdkcore: invalid OIDC discovery JSON: %w", err)
	}
	metaIssuer := strings.TrimSpace(meta.Issuer)
	if metaIssuer == "" {
		return "", errors.New("sdkcore: OIDC discovery metadata is missing issuer")
	}
	if !sameNormalizedIssuer(metaIssuer, c.issuer) {
		return "", fmt.Errorf("%w: got %q, want %q", ErrIssuerMismatch, metaIssuer, c.issuer)
	}
	if strings.TrimSpace(meta.TokenEndpoint) == "" {
		return "", errors.New("sdkcore: OIDC discovery metadata is missing token_endpoint")
	}

	endpoint, err := c.validateDiscoveredTokenEndpoint(meta.TokenEndpoint)
	if err != nil {
		return "", fmt.Errorf("sdkcore: invalid discovery token_endpoint: %w", err)
	}

	c.mu.Lock()
	c.tokenEndpoint = endpoint
	c.discoveredIssuer = metaIssuer
	c.mu.Unlock()
	return endpoint, nil
}

func (c *oidcClient) validateDiscoveredTokenEndpoint(raw string) (string, error) {
	// Never allow a discovered token_endpoint to downgrade an https:// issuer
	// to non-loopback http://, or redirect an opted-in http:// issuer to a
	// different plain-HTTP origin.
	allowHTTP := c.options.AllowInsecureHTTP && c.issuerURL.Scheme == "http"
	endpoint, err := ValidateEndpoint(raw, ValidateEndpointOptions{
		AllowInsecureHTTP: allowHTTP,
		AllowQuery:        true,
	})
	if err != nil {
		return "", err
	}
	parsed, err := url.Parse(endpoint)
	if err != nil {
		return "", err
	}
	if parsed.Scheme == "http" && !isLoopbackHost(parsed.Hostname()) && !sameOrigin(parsed, c.issuerURL) {
		return "", errors.New("non-loopback http:// token_endpoint must match the issuer origin")
	}
	return endpoint, nil
}

func (c *oidcClient) exchange(ctx context.Context, form url.Values, prior *TokenGrant) (TokenGrant, error) {
	tokenEndpoint, err := c.discoverTokenEndpoint(ctx)
	if err != nil {
		return TokenGrant{}, err
	}

	values := url.Values{}
	for k, v := range form {
		values[k] = append([]string(nil), v...)
	}
	if c.options.ClientID != "" && values.Get("client_id") == "" {
		values.Set("client_id", c.options.ClientID)
	}
	if prior == nil {
		if c.options.Audience != "" && values.Get("audience") == "" {
			values.Set("audience", c.options.Audience)
		}
		if len(c.options.Scopes) > 0 && values.Get("scope") == "" {
			values.Set("scope", strings.Join(c.options.Scopes, " "))
		}
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, tokenEndpoint, strings.NewReader(values.Encode()))
	if err != nil {
		return TokenGrant{}, fmt.Errorf("sdkcore: build token request: %w", err)
	}
	req.Header.Set("Accept", "application/json")
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")

	reqStart := time.Now()
	resp, err := c.httpClient.Do(req)
	if err != nil {
		return TokenGrant{}, fmt.Errorf("sdkcore: token request failed: %w", err)
	}
	defer resp.Body.Close()
	c.observeDate(resp)

	body, err := readBoundedBody(resp.Body)
	if err != nil {
		return TokenGrant{}, fmt.Errorf("sdkcore: read token response: %w", err)
	}

	if resp.StatusCode == http.StatusUnauthorized || resp.StatusCode == http.StatusForbidden {
		code, desc := extractOAuthError(resp.Header.Get("Content-Type"), body)
		return TokenGrant{}, &AuthenticationError{
			StatusCode:  resp.StatusCode,
			Code:        code,
			Description: desc,
		}
	}
	if resp.StatusCode == http.StatusBadRequest {
		code, desc := extractOAuthError(resp.Header.Get("Content-Type"), body)
		if code == "invalid_grant" || code == "invalid_client" {
			return TokenGrant{}, &AuthenticationError{
				StatusCode:  resp.StatusCode,
				Code:        code,
				Description: desc,
			}
		}
		return TokenGrant{}, &OIDCError{
			StatusCode:  resp.StatusCode,
			Code:        code,
			Description: desc,
		}
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		code, desc := extractOAuthError(resp.Header.Get("Content-Type"), body)
		return TokenGrant{}, &OIDCError{
			StatusCode:  resp.StatusCode,
			Code:        code,
			Description: desc,
		}
	}

	// Anchor expiry conservatively to request start adjusted by any newly
	// observed server clock skew so round-trip latency never overstates expiry.
	elapsed := max(time.Since(reqStart), 0)
	baseTime := c.sdk.clock.Now().Add(-elapsed)
	return parseTokenResponse(body, baseTime, prior)
}

func (c *oidcClient) observeDate(resp *http.Response) {
	// Cached responses carry an Age header; ignore Date so stale caches do not
	// pull the client's clock backwards.
	if strings.TrimSpace(resp.Header.Get("Age")) != "" {
		return
	}
	dateHeader := strings.TrimSpace(resp.Header.Get("Date"))
	if dateHeader == "" {
		return
	}
	if parsed, err := http.ParseTime(dateHeader); err == nil {
		c.sdk.clock.ObserveServerTime(parsed)
	}
}

func readBoundedBody(r io.Reader) ([]byte, error) {
	limited := io.LimitReader(r, maxOIDCResponseBytes+1)
	data, err := io.ReadAll(limited)
	if err != nil {
		return nil, err
	}
	if len(data) > maxOIDCResponseBytes {
		return nil, errors.New("response body exceeds 1 MiB limit")
	}
	return data, nil
}

func extractOAuthError(contentType string, body []byte) (code, description string) {
	if strings.TrimSpace(contentType) != "" {
		mediaType, _, err := mime.ParseMediaType(contentType)
		if err != nil || (mediaType != "application/json" && mediaType != "application/problem+json") {
			return "", ""
		}
	}
	var payload struct {
		Error            string `json:"error"`
		ErrorDescription string `json:"error_description"`
		Detail           string `json:"detail"`
	}
	if err := json.Unmarshal(body, &payload); err != nil {
		return "", ""
	}
	desc := strings.TrimSpace(payload.ErrorDescription)
	if desc == "" {
		desc = strings.TrimSpace(payload.Detail)
	}
	return strings.TrimSpace(payload.Error), truncateRunes(desc, maxErrorDescriptionLen)
}

func truncateRunes(s string, maxRunes int) string {
	if maxRunes <= 0 || len(s) <= maxRunes {
		return s
	}
	count := 0
	for idx := range s {
		if count == maxRunes {
			return s[:idx] + "..."
		}
		count++
	}
	return s
}

func parseTokenResponse(body []byte, now time.Time, prior *TokenGrant) (TokenGrant, error) {
	var raw map[string]json.RawMessage
	if err := json.Unmarshal(body, &raw); err != nil {
		return TokenGrant{}, fmt.Errorf("sdkcore: invalid token response JSON: %w", err)
	}

	var accessToken string
	if v, ok := raw["access_token"]; ok {
		if err := json.Unmarshal(v, &accessToken); err != nil {
			return TokenGrant{}, errors.New("sdkcore: CAS did not return a bearer access token")
		}
	}
	if strings.TrimSpace(accessToken) == "" {
		return TokenGrant{}, errors.New("sdkcore: CAS did not return a bearer access token")
	}

	tokenType := "Bearer"
	if v, ok := raw["token_type"]; ok {
		var tt string
		if err := json.Unmarshal(v, &tt); err != nil || !strings.EqualFold(tt, "Bearer") {
			return TokenGrant{}, errors.New("sdkcore: CAS did not return a bearer access token")
		}
		tokenType = "Bearer"
	}

	var expiresIn int64 = 3600
	if v, ok := raw["expires_in"]; ok {
		var parsed *int64
		if err := json.Unmarshal(v, &parsed); err != nil || parsed == nil || *parsed <= 0 {
			return TokenGrant{}, errors.New("sdkcore: invalid token lifetime")
		}
		expiresIn = min(*parsed, maxExpiresInSeconds)
	}

	lifetime := time.Duration(expiresIn) * time.Second
	grant := TokenGrant{
		AccessToken: AccessToken{
			Value:     accessToken,
			TokenType: tokenType,
			ExpiresAt: now.Add(lifetime),
			Lifetime:  lifetime,
		},
	}

	if v, ok := raw["refresh_token"]; ok {
		var rt *string
		if err := json.Unmarshal(v, &rt); err == nil && rt != nil {
			grant.RefreshToken = *rt
		}
	} else if prior != nil {
		grant.RefreshToken = prior.RefreshToken
	}

	if v, ok := raw["id_token"]; ok {
		var idt *string
		if err := json.Unmarshal(v, &idt); err == nil && idt != nil {
			grant.IDToken = *idt
		}
	} else if prior != nil {
		grant.IDToken = prior.IDToken
	}

	if v, ok := raw["scope"]; ok {
		var scopeStr *string
		if err := json.Unmarshal(v, &scopeStr); err == nil && scopeStr != nil {
			grant.Scopes = strings.Fields(*scopeStr)
		}
	} else if prior != nil && len(prior.Scopes) > 0 {
		grant.Scopes = append([]string(nil), prior.Scopes...)
	}

	return grant, nil
}

func sameNormalizedIssuer(left, right string) bool {
	return strings.TrimRight(strings.TrimSpace(left), "/") == strings.TrimRight(strings.TrimSpace(right), "/")
}

func sameOrigin(a, b *url.URL) bool {
	return strings.EqualFold(a.Scheme, b.Scheme) &&
		strings.EqualFold(a.Hostname(), b.Hostname()) &&
		effectivePort(a) == effectivePort(b)
}

func effectivePort(u *url.URL) string {
	if p := u.Port(); p != "" {
		return p
	}
	switch strings.ToLower(u.Scheme) {
	case "https":
		return "443"
	case "http":
		return "80"
	default:
		return ""
	}
}
