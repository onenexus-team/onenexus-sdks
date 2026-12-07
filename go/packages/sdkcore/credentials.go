package sdkcore

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/url"
	"strings"
	"sync"
	"time"
)

var (
	// ErrStaleCredentials is returned when a credential's stored access token is
	// stale or expired and no refresh mechanism is configured.
	ErrStaleCredentials = errors.New("sdkcore: access token is stale and no refresh grant is configured")

	// ErrIssuerMismatch is returned when an OIDC discovery document advertises an
	// issuer that does not match the configured issuer URL.
	ErrIssuerMismatch = errors.New("sdkcore: discovered issuer does not match configured issuer")
)

var (
	_ Credentials = (*TokenCache)(nil)
	_ Credentials = (*TokenGrantCredentials)(nil)
	_ Credentials = (*PrivateKeyJWTCredentials)(nil)
	_ Credentials = (*WorkloadIdentityCredentials)(nil)

	_ Invalidator = (*TokenCache)(nil)
	_ Invalidator = (*TokenGrantCredentials)(nil)
	_ Invalidator = (*PrivateKeyJWTCredentials)(nil)
	_ Invalidator = (*WorkloadIdentityCredentials)(nil)
)

const (
	// renewalWindow is how long before expiry Token starts renewing a still
	// usable token in the background, clamped to half the token's lifetime.
	renewalWindow = 5 * time.Minute
	// refreshCooldown is how long after a failed refresh no background renewal
	// starts, and how old a cached token must be before Invalidate drops it.
	refreshCooldown = 10 * time.Second
)

// AuthenticationError indicates that CAS rejected the presented credentials
// (HTTP 401/403, or HTTP 400 with OAuth error invalid_grant or invalid_client).
type AuthenticationError struct {
	StatusCode  int
	Code        string
	Description string
}

func (e *AuthenticationError) Error() string {
	var b strings.Builder
	b.WriteString("sdkcore: authentication failed")
	if e.StatusCode != 0 {
		fmt.Fprintf(&b, " (HTTP %d", e.StatusCode)
		if e.Code != "" {
			fmt.Fprintf(&b, ", %s", e.Code)
		}
		b.WriteByte(')')
	} else if e.Code != "" {
		fmt.Fprintf(&b, " (%s)", e.Code)
	}
	if e.Description != "" {
		b.WriteString(": ")
		b.WriteString(e.Description)
	}
	return b.String()
}

// OIDCError indicates a non-2xx OIDC discovery or token endpoint response that
// is not an authentication rejection (for example HTTP 429 or 503).
type OIDCError struct {
	StatusCode  int
	Code        string
	Description string
}

func (e *OIDCError) Error() string {
	var b strings.Builder
	fmt.Fprintf(&b, "sdkcore: OIDC request failed (HTTP %d", e.StatusCode)
	if e.Code != "" {
		fmt.Fprintf(&b, ", %s", e.Code)
	}
	b.WriteByte(')')
	if e.Description != "" {
		b.WriteString(": ")
		b.WriteString(e.Description)
	}
	return b.String()
}

// AccessToken represents a bearer token and its server-adjusted expiry time.
// Formatting via fmt or log/slog redacts the raw token value.
type AccessToken struct {
	Value     string
	TokenType string
	ExpiresAt time.Time
	Lifetime  time.Duration
}

func (t AccessToken) effectiveTokenType() string {
	if t.TokenType == "" {
		return "Bearer"
	}
	return t.TokenType
}

// AuthorizationHeader returns the HTTP Authorization header value for this token.
func (t AccessToken) AuthorizationHeader() string {
	return t.effectiveTokenType() + " " + t.Value
}

// String redacts the raw bearer token value when formatted with fmt.
func (t AccessToken) String() string {
	expiry := "zero"
	if !t.ExpiresAt.IsZero() {
		expiry = t.ExpiresAt.UTC().Format(time.RFC3339)
	}
	return fmt.Sprintf("AccessToken{TokenType:%q, ExpiresAt:%s, Value:[REDACTED]}", t.effectiveTokenType(), expiry)
}

// GoString redacts the raw bearer token value when formatted with %#v.
func (t AccessToken) GoString() string {
	return t.String()
}

// LogValue redacts the raw bearer token value when logged with log/slog.
func (t AccessToken) LogValue() slog.Value {
	return slog.GroupValue(
		slog.String("token_type", t.effectiveTokenType()),
		slog.Time("expires_at", t.ExpiresAt),
		slog.String("value", "[REDACTED]"),
	)
}

// TokenGrant is a grant returned by CAS or supplied by an external login flow.
// Formatting via fmt or log/slog redacts access, refresh, and ID token values.
type TokenGrant struct {
	AccessToken  AccessToken
	RefreshToken string
	// IDToken is stored verbatim as returned by the issuer without signature or
	// claim verification. Callers that rely on ID token claims must verify the
	// token against the issuer's JWKS before trusting them.
	IDToken string
	Scopes  []string
}

func (g TokenGrant) clone() TokenGrant {
	out := g
	if g.Scopes != nil {
		out.Scopes = append([]string(nil), g.Scopes...)
	}
	return out
}

// String redacts secret token material when formatted with fmt.
func (g TokenGrant) String() string {
	return fmt.Sprintf(
		"TokenGrant{AccessToken:%s, HasRefreshToken:%t, HasIDToken:%t, Scopes:%q}",
		g.AccessToken.String(),
		g.RefreshToken != "",
		g.IDToken != "",
		g.Scopes,
	)
}

// GoString redacts secret token material when formatted with %#v.
func (g TokenGrant) GoString() string {
	return g.String()
}

// LogValue redacts secret token material when logged with log/slog.
func (g TokenGrant) LogValue() slog.Value {
	return slog.GroupValue(
		slog.Any("access_token", g.AccessToken),
		slog.Bool("has_refresh_token", g.RefreshToken != ""),
		slog.Bool("has_id_token", g.IDToken != ""),
		slog.Any("scopes", g.Scopes),
	)
}

// Credentials supplies valid bearer tokens for OneNexus service requests.
type Credentials interface {
	Token(ctx context.Context) (AccessToken, error)
}

// Invalidator is implemented by Credentials that can be told a service refused
// one of their tokens before it expired, for example because CAS removed the
// key that signed it or the grant behind it was revoked. Transport calls it on
// every HTTP 401 response; code that sends tokens itself (for example over
// gRPC) calls it on its own 401 or UNAUTHENTICATED. Invalidate must not block,
// panic, or start a refresh: the next Token call obtains the replacement.
type Invalidator interface {
	Invalidate(token AccessToken)
}

// MintFunc acquires a fresh TokenGrant for TokenCache. prior is a copy of the
// previously stored grant, or nil if the cache has never held a grant.
type MintFunc func(ctx context.Context, prior *TokenGrant) (TokenGrant, error)

type refreshFlight struct {
	done  chan struct{}
	token AccessToken
	err   error
}

// TokenCache caches a TokenGrant and coalesces concurrent refreshes into a
// single in-flight mint operation while honoring individual caller cancellations.
// TokenCache implements Credentials and Invalidator.
type TokenCache struct {
	mint      MintFunc
	clock     Clock
	leeway    time.Duration
	onRefresh func(TokenGrant)

	mu          sync.Mutex
	hasGrant    bool
	grant       TokenGrant
	storedAt    time.Time // when a refresh stored grant; zero for a seeded grant
	rejected    bool      // grant.AccessToken was invalidated
	lastFailure time.Time // when the last refresh failed; zero after a success
	inFlight    *refreshFlight
}

// NewTokenCache constructs a TokenCache backed by mint, using clock (or
// NewSystemClock(nil) when nil) and proactive refresh leeway.
//
// A zero or negative leeway makes callers wait for a refresh only at or after
// ExpiresAt; the background renewal window described on Token still applies.
// Supply DefaultRefreshLeeway for standard proactive refresh behavior. A nil
// mint creates a cache that returns ErrStaleCredentials once any seeded grant
// becomes stale.
func NewTokenCache(mint MintFunc, clock Clock, leeway time.Duration) *TokenCache {
	if clock == nil {
		clock = NewSystemClock(nil)
	}
	if leeway < 0 {
		leeway = 0
	}
	return &TokenCache{
		mint:   mint,
		clock:  clock,
		leeway: leeway,
	}
}

// Seed populates the cache with an initial grant.
func (c *TokenCache) Seed(grant TokenGrant) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.grant = grant.clone()
	c.hasGrant = true
	c.storedAt = time.Time{}
	c.rejected = false
	// A new grant may cure what made the last refresh fail (a revoked refresh token).
	c.lastFailure = time.Time{}
}

// Grant returns a snapshot of the most recently stored TokenGrant.
func (c *TokenCache) Grant() (TokenGrant, bool) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if !c.hasGrant {
		return TokenGrant{}, false
	}
	return c.grant.clone(), true
}

// Token returns the cached AccessToken while it is usable: present, not
// invalidated, and more than the refresh leeway from expiry. In the renewal
// window (the last 5 minutes before expiry, clamped to half the token's
// lifetime) it still returns the cached token at once, and starts a refresh
// that no caller waits for unless one is already running or the last refresh
// failed less than 10 seconds ago; a failed renewal reaches no caller. Without
// a usable token, callers start or join a single-flight refresh and get its
// token or its error; an expired cached token is never returned.
//
// Canceling ctx stops waiting for this caller without canceling the shared
// refresh for other concurrent waiters. Context values (such as trace or
// request metadata) are propagated to mint via context.WithoutCancel.
func (c *TokenCache) Token(ctx context.Context) (AccessToken, error) {
	if err := ctx.Err(); err != nil {
		return AccessToken{}, err
	}

	c.mu.Lock()
	now := c.clock.Now()
	if token, renew, ok := c.usableTokenLocked(now); ok {
		if renew && c.mint != nil && c.inFlight == nil && !recent(now, c.lastFailure, refreshCooldown) {
			c.startRefreshLocked(ctx)
		}
		c.mu.Unlock()
		return token, nil
	}

	flight := c.inFlight
	if flight == nil {
		if c.mint == nil {
			c.mu.Unlock()
			return AccessToken{}, ErrStaleCredentials
		}
		flight = c.startRefreshLocked(ctx)
	}
	c.mu.Unlock()

	select {
	case <-flight.done:
		return flight.token, flight.err
	case <-ctx.Done():
		return AccessToken{}, ctx.Err()
	}
}

// Invalidate tells the cache that a service refused token before it expired.
// If token is still the cached access token, was stored at least 10 seconds
// ago (a seeded grant counts as old), and the cache can mint a replacement,
// the cache stops returning it and the next Token call waits for a new one.
// The rest of the grant, such as the refresh token, is kept. Otherwise
// Invalidate does nothing. It never waits for or starts a refresh.
func (c *TokenCache) Invalidate(token AccessToken) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.mint == nil || !c.hasGrant || token.Value == "" || token.Value != c.grant.AccessToken.Value {
		return
	}
	if recent(c.clock.Now(), c.storedAt, refreshCooldown) {
		return
	}
	c.rejected = true
}

func (c *TokenCache) startRefreshLocked(ctx context.Context) *refreshFlight {
	flight := &refreshFlight{done: make(chan struct{})}
	c.inFlight = flight
	var prior *TokenGrant
	if c.hasGrant {
		snapshot := c.grant.clone()
		prior = &snapshot
	}
	go c.runRefresh(context.WithoutCancel(ctx), flight, prior)
	return flight
}

func (c *TokenCache) runRefresh(refreshCtx context.Context, flight *refreshFlight, prior *TokenGrant) {
	defer close(flight.done)

	grant, err := c.mint(refreshCtx, prior)
	now := c.clock.Now()
	if err == nil {
		if strings.TrimSpace(grant.AccessToken.Value) == "" {
			err = errors.New("sdkcore: minted access token value must not be empty")
		} else if !grant.AccessToken.ExpiresAt.After(now) {
			err = errors.New("sdkcore: minted access token expiry must be in the future")
		} else {
			if grant.AccessToken.TokenType == "" {
				grant.AccessToken.TokenType = "Bearer"
			}
			if grant.AccessToken.Lifetime <= 0 {
				grant.AccessToken.Lifetime = grant.AccessToken.ExpiresAt.Sub(now)
			}
		}
	}

	var refreshed TokenGrant
	var onRefresh func(TokenGrant)

	c.mu.Lock()
	if err == nil {
		stored := grant.clone()
		c.grant = stored
		c.hasGrant = true
		c.storedAt = now
		c.rejected = false
		c.lastFailure = time.Time{}
		flight.token = stored.AccessToken
		if c.onRefresh != nil {
			refreshed = stored.clone()
			onRefresh = c.onRefresh
		}
	} else {
		flight.err = err
		c.lastFailure = now
	}
	if c.inFlight == flight {
		c.inFlight = nil
	}
	c.mu.Unlock()

	if onRefresh != nil {
		onRefresh(refreshed)
	}
}

// usableTokenLocked returns the cached access token if it can still be used,
// and whether it is inside the renewal window. Both the leeway and the window
// are clamped to half the token's lifetime when it is known; a leeway at least
// as long as the window leaves no window.
func (c *TokenCache) usableTokenLocked(now time.Time) (token AccessToken, renew, ok bool) {
	if !c.hasGrant || c.rejected {
		return AccessToken{}, false, false
	}
	token = c.grant.AccessToken
	if strings.TrimSpace(token.Value) == "" {
		return AccessToken{}, false, false
	}
	leeway, window := c.leeway, renewalWindow
	if token.Lifetime > 0 {
		leeway = min(leeway, token.Lifetime/2)
		window = min(window, token.Lifetime/2)
	}
	remaining := token.ExpiresAt.Sub(now)
	if remaining <= leeway {
		return AccessToken{}, false, false
	}
	return token, remaining <= window, true
}

// recent reports whether t is set and less than d away from now. A t more than
// d ahead of now (the clock was set back) counts as long ago, so a clock
// correction cannot stall renewals or invalidation until the clock catches up.
func recent(now, t time.Time, d time.Duration) bool {
	if t.IsZero() {
		return false
	}
	age := now.Sub(t)
	return age < d && age > -d
}

// TokenGrantConfig configures TokenGrantCredentials created via
// SDK.NewTokenGrantCredentials.
type TokenGrantConfig struct {
	OIDCOptions
	// Grant is the initial externally obtained token grant.
	Grant TokenGrant
	// OnRefresh is an optional callback invoked with a copy of the newly stored
	// TokenGrant whenever a refresh succeeds, background renewals included (for
	// example, to persist rotated refresh tokens). It runs without holding the
	// cache lock before waiting Token calls return.
	OnRefresh func(TokenGrant)
}

// TokenGrantCredentials wraps a static AccessToken or a refreshable TokenGrant.
type TokenGrantCredentials struct {
	cache *TokenCache
}

// NewStaticTokenCredentials wraps an externally obtained AccessToken with no
// refresh path. Once the token enters the refresh leeway window, Token returns
// ErrStaleCredentials.
func NewStaticTokenCredentials(token AccessToken, clock Clock, leeway time.Duration) (*TokenGrantCredentials, error) {
	if strings.TrimSpace(token.Value) == "" {
		return nil, errors.New("sdkcore: access token value must not be empty")
	}
	if token.ExpiresAt.IsZero() {
		return nil, errors.New("sdkcore: access token ExpiresAt must not be zero")
	}
	if token.TokenType == "" {
		token.TokenType = "Bearer"
	}
	cache := NewTokenCache(nil, clock, leeway)
	cache.Seed(TokenGrant{AccessToken: token})
	return &TokenGrantCredentials{cache: cache}, nil
}

// NewTokenGrantCredentials wraps cfg.Grant and optionally refreshes it through
// this SDK's HTTP transport when cfg.Grant.RefreshToken is non-empty.
func (s *SDK) NewTokenGrantCredentials(cfg TokenGrantConfig) (*TokenGrantCredentials, error) {
	if s == nil {
		return nil, errors.New("sdkcore: SDK must not be nil")
	}
	grant := cfg.Grant
	hasAccess := strings.TrimSpace(grant.AccessToken.Value) != ""
	hasRefresh := strings.TrimSpace(grant.RefreshToken) != ""
	if !hasAccess && !hasRefresh {
		return nil, errors.New("sdkcore: grant must include an access token or refresh token")
	}
	if hasAccess && grant.AccessToken.ExpiresAt.IsZero() {
		return nil, errors.New("sdkcore: access token ExpiresAt must not be zero when access token is provided")
	}
	if hasAccess && grant.AccessToken.TokenType == "" {
		grant.AccessToken.TokenType = "Bearer"
	}

	var mint MintFunc
	if hasRefresh {
		oidc, err := newOIDCClient(s, cfg.OIDCOptions)
		if err != nil {
			return nil, err
		}
		mint = func(refreshCtx context.Context, prior *TokenGrant) (TokenGrant, error) {
			if prior == nil || strings.TrimSpace(prior.RefreshToken) == "" {
				return TokenGrant{}, ErrStaleCredentials
			}
			reqCtx, cancel := oidc.withTimeout(refreshCtx)
			defer cancel()
			form := url.Values{
				"grant_type":    {"refresh_token"},
				"refresh_token": {prior.RefreshToken},
			}
			return oidc.exchange(reqCtx, form, prior)
		}
	}

	cache := NewTokenCache(mint, s.clock, s.refreshLeeway)
	cache.onRefresh = cfg.OnRefresh
	cache.Seed(grant)
	return &TokenGrantCredentials{cache: cache}, nil
}

// Snapshot returns the most recently stored TokenGrant.
func (c *TokenGrantCredentials) Snapshot() (TokenGrant, bool) {
	return c.cache.Grant()
}

// Token returns a fresh AccessToken, refreshing via OAuth refresh_token when configured.
func (c *TokenGrantCredentials) Token(ctx context.Context) (AccessToken, error) {
	return c.cache.Token(ctx)
}

// Invalidate reports that a service refused token; see TokenCache.Invalidate.
// It does nothing without a refresh token, since the access token could not be
// replaced. The refresh token is kept.
func (c *TokenGrantCredentials) Invalidate(token AccessToken) {
	c.cache.Invalidate(token)
}
