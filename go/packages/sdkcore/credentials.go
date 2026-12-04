package sdkcore

import (
	"context"
	"errors"
	"fmt"
	"net/url"
	"strings"
	"sync"
	"time"
)

// ErrStaleCredentials is returned when a credential's stored access token is
// stale or expired and no refresh mechanism is configured.
var ErrStaleCredentials = errors.New("sdkcore: access token is stale and no refresh grant is configured")

// AuthenticationError indicates that CAS rejected the presented credentials
// (for example, HTTP 401/403 or HTTP 400 invalid_grant / invalid_client).
type AuthenticationError struct {
	Message    string
	OAuthError string
	StatusCode int
	Err        error
}

func (e *AuthenticationError) Error() string {
	if e.OAuthError != "" {
		return fmt.Sprintf("sdkcore: authentication failed (%s): %s", e.OAuthError, e.Message)
	}
	return fmt.Sprintf("sdkcore: authentication failed: %s", e.Message)
}

func (e *AuthenticationError) Unwrap() error { return e.Err }

// AccessToken represents a bearer token and its server-adjusted expiry time.
type AccessToken struct {
	Value     string
	TokenType string
	ExpiresAt time.Time
	Lifetime  time.Duration
}

// AuthorizationHeader returns the HTTP Authorization header value for this token.
func (t AccessToken) AuthorizationHeader() string {
	tokenType := t.TokenType
	if tokenType == "" {
		tokenType = "Bearer"
	}
	return tokenType + " " + t.Value
}

// TokenGrant is a grant returned by CAS or supplied by an external login flow.
type TokenGrant struct {
	AccessToken  AccessToken
	RefreshToken string
	IDToken      string
	Scopes       []string
}

func (g TokenGrant) clone() TokenGrant {
	out := g
	if g.Scopes != nil {
		out.Scopes = append([]string(nil), g.Scopes...)
	}
	return out
}

// Credentials supplies valid bearer tokens for OneNexus service requests.
type Credentials interface {
	Token(ctx context.Context) (AccessToken, error)
}

type refreshFlight struct {
	done  chan struct{}
	token AccessToken
	err   error
}

// TokenCache caches a TokenGrant and coalesces concurrent refreshes into a
// single in-flight mint operation while honoring individual caller cancellations.
type TokenCache struct {
	clock  Clock
	leeway time.Duration

	mu       sync.Mutex
	hasGrant bool
	grant    TokenGrant
	inFlight *refreshFlight
}

// NewTokenCache constructs a TokenCache using clock (or SystemClock) and leeway.
func NewTokenCache(clock Clock, leeway time.Duration) *TokenCache {
	if clock == nil {
		clock = NewSystemClock(nil)
	}
	if leeway < 0 {
		leeway = 0
	}
	return &TokenCache{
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

// GetOrRefresh returns the cached AccessToken if fresh, otherwise starts or
// joins a single-flight refresh. Canceling ctx stops waiting for this caller
// without canceling the shared refresh for other concurrent waiters.
// If mint fails, an expired cached token is never returned.
func (c *TokenCache) GetOrRefresh(
	ctx context.Context,
	mint func(ctx context.Context, prior *TokenGrant) (TokenGrant, error),
) (AccessToken, error) {
	if err := ctx.Err(); err != nil {
		return AccessToken{}, err
	}

	c.mu.Lock()
	if token, ok := c.freshTokenLocked(); ok {
		c.mu.Unlock()
		return token, nil
	}

	flight := c.inFlight
	if flight == nil {
		flight = &refreshFlight{done: make(chan struct{})}
		c.inFlight = flight
		var prior *TokenGrant
		if c.hasGrant {
			snapshot := c.grant.clone()
			prior = &snapshot
		}
		go c.runRefresh(flight, prior, mint)
	}
	c.mu.Unlock()

	select {
	case <-flight.done:
		return flight.token, flight.err
	case <-ctx.Done():
		return AccessToken{}, ctx.Err()
	}
}

func (c *TokenCache) runRefresh(
	flight *refreshFlight,
	prior *TokenGrant,
	mint func(ctx context.Context, prior *TokenGrant) (TokenGrant, error),
) {
	defer close(flight.done)
	// Shared refresh is not tied to any single waiter's context; the mint
	// function applies the SDK's logical timeout.
	grant, err := mint(context.Background(), prior)

	c.mu.Lock()
	defer c.mu.Unlock()
	if err == nil {
		c.grant = grant.clone()
		c.hasGrant = true
		flight.token = grant.AccessToken
	} else {
		flight.err = err
	}
	if c.inFlight == flight {
		c.inFlight = nil
	}
}

func (c *TokenCache) freshTokenLocked() (AccessToken, bool) {
	if !c.hasGrant {
		return AccessToken{}, false
	}
	token := c.grant.AccessToken
	if strings.TrimSpace(token.Value) == "" {
		return AccessToken{}, false
	}
	leeway := c.leeway
	if token.Lifetime > 0 && token.Lifetime/2 < leeway {
		leeway = token.Lifetime / 2
	}
	if token.ExpiresAt.Sub(c.clock.Now()) > leeway {
		return token, true
	}
	return AccessToken{}, false
}

// TokenGrantCredentials wraps a static AccessToken or a refreshable TokenGrant.
type TokenGrantCredentials struct {
	cache *TokenCache
	oidc  *oidcClient
}

// NewStaticTokenCredentials wraps an externally obtained AccessToken with no refresh path.
// Once the token enters the refresh leeway window, Token returns ErrStaleCredentials.
func NewStaticTokenCredentials(token AccessToken, clock Clock, leeway time.Duration) (*TokenGrantCredentials, error) {
	if strings.TrimSpace(token.Value) == "" {
		return nil, errors.New("sdkcore: access token value must not be empty")
	}
	if token.TokenType == "" {
		token.TokenType = "Bearer"
	}
	cache := NewTokenCache(clock, leeway)
	cache.Seed(TokenGrant{AccessToken: token})
	return &TokenGrantCredentials{cache: cache}, nil
}

// NewTokenGrantCredentials wraps grant and optionally refreshes it through sdk's HTTP transport
// when grant.RefreshToken is non-empty.
func (s *SDK) NewTokenGrantCredentials(grant TokenGrant, opts OIDCOptions) (*TokenGrantCredentials, error) {
	if strings.TrimSpace(grant.AccessToken.Value) == "" && strings.TrimSpace(grant.RefreshToken) == "" {
		return nil, errors.New("sdkcore: grant must include an access token or refresh token")
	}
	if grant.AccessToken.TokenType == "" && grant.AccessToken.Value != "" {
		grant.AccessToken.TokenType = "Bearer"
	}
	var oidc *oidcClient
	if strings.TrimSpace(grant.RefreshToken) != "" {
		var err error
		oidc, err = newOIDCClient(s, opts)
		if err != nil {
			return nil, err
		}
	}
	cache := NewTokenCache(s.clock, s.refreshLeeway)
	cache.Seed(grant)
	return &TokenGrantCredentials{cache: cache, oidc: oidc}, nil
}

// Snapshot returns the most recently stored TokenGrant.
func (c *TokenGrantCredentials) Snapshot() (TokenGrant, bool) {
	return c.cache.Grant()
}

// Token returns a fresh AccessToken, refreshing via OAuth refresh_token when configured.
func (c *TokenGrantCredentials) Token(ctx context.Context) (AccessToken, error) {
	return c.cache.GetOrRefresh(ctx, func(refreshCtx context.Context, prior *TokenGrant) (TokenGrant, error) {
		if c.oidc == nil || prior == nil || strings.TrimSpace(prior.RefreshToken) == "" {
			return TokenGrant{}, ErrStaleCredentials
		}
		form := url.Values{
			"grant_type":    {"refresh_token"},
			"refresh_token": {prior.RefreshToken},
		}
		return c.oidc.exchange(refreshCtx, form, prior)
	})
}
