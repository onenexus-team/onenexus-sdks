package sdkcore

import (
	"context"
	"errors"
	"fmt"
	"net/url"
	"os"
	"strings"
)

const (
	// WorkloadIdentityGrantType is the custom OAuth grant type CAS recognizes
	// for exchanging external workload identity tokens.
	WorkloadIdentityGrantType = "urn:onenexus:params:oauth:grant-type:workload-identity"

	// WorkloadIdentitySubjectTokenType is the subject_token_type sent for JWT
	// workload identity tokens.
	WorkloadIdentitySubjectTokenType = "urn:ietf:params:oauth:token-type:jwt"

	// DefaultWorkloadIdentityTokenPath is the neutral default mount path for
	// runtime-projected workload identity tokens.
	DefaultWorkloadIdentityTokenPath = "/var/run/secrets/onenexus/token"
)

// SubjectTokenProvider returns a fresh workload subject token (for example, a
// SPIRE JWT-SVID or projected runtime assertion) on every token refresh.
type SubjectTokenProvider func(ctx context.Context) (string, error)

// WorkloadIdentityConfig configures WorkloadIdentityCredentials.
type WorkloadIdentityConfig struct {
	OIDCOptions
	// SubjectTokenProvider supplies a fresh subject token on every refresh.
	SubjectTokenProvider SubjectTokenProvider
}

// WorkloadIdentityCredentials exchanges a dynamically supplied workload subject
// token for a CAS access token, invoking SubjectTokenProvider on every refresh.
type WorkloadIdentityCredentials struct {
	oidc     *oidcClient
	cache    *TokenCache
	provider SubjectTokenProvider
}

// NewWorkloadIdentityCredentials constructs WorkloadIdentityCredentials backed
// by a caller-supplied SubjectTokenProvider and this SDK's HTTP transport.
func (s *SDK) NewWorkloadIdentityCredentials(cfg WorkloadIdentityConfig) (*WorkloadIdentityCredentials, error) {
	if cfg.SubjectTokenProvider == nil {
		return nil, errors.New("sdkcore: WorkloadIdentityCredentials requires SubjectTokenProvider")
	}
	oidc, err := newOIDCClient(s, cfg.OIDCOptions)
	if err != nil {
		return nil, err
	}
	return &WorkloadIdentityCredentials{
		oidc:     oidc,
		cache:    NewTokenCache(s.clock, s.refreshLeeway),
		provider: cfg.SubjectTokenProvider,
	}, nil
}

// Token returns a fresh CAS access token, exchanging a newly fetched subject
// token when the cached CAS token is missing or stale.
func (c *WorkloadIdentityCredentials) Token(ctx context.Context) (AccessToken, error) {
	return c.cache.GetOrRefresh(ctx, func(refreshCtx context.Context, _ *TokenGrant) (TokenGrant, error) {
		reqCtx, cancel := c.oidc.withTimeout(refreshCtx)
		defer cancel()

		raw, err := c.provider(reqCtx)
		if err != nil {
			return TokenGrant{}, err
		}
		subject := strings.TrimSpace(raw)
		if subject == "" {
			return TokenGrant{}, &AuthenticationError{
				Message: "workload identity subject token is empty",
			}
		}

		form := url.Values{
			"grant_type":         {WorkloadIdentityGrantType},
			"subject_token_type": {WorkloadIdentitySubjectTokenType},
			"subject_token":      {subject},
		}
		return c.oidc.exchangeWithContext(reqCtx, form, nil)
	})
}

// WorkloadIdentityFileConfig configures WorkloadIdentityFileCredentials.
type WorkloadIdentityFileConfig struct {
	OIDCOptions
	// TokenPath is the filesystem path to the runtime-projected workload token.
	// Defaults to DefaultWorkloadIdentityTokenPath when empty.
	TokenPath string
}

// WorkloadIdentityFileCredentials exchanges a file-mounted identity token for a
// CAS access token, re-reading the file on every refresh to pick up rotations.
type WorkloadIdentityFileCredentials struct {
	inner *WorkloadIdentityCredentials
}

// NewWorkloadIdentityFileCredentials constructs file-backed workload identity
// credentials using this SDK's HTTP transport.
func (s *SDK) NewWorkloadIdentityFileCredentials(cfg WorkloadIdentityFileConfig) (*WorkloadIdentityFileCredentials, error) {
	tokenPath := strings.TrimSpace(cfg.TokenPath)
	if tokenPath == "" {
		tokenPath = DefaultWorkloadIdentityTokenPath
	}
	inner, err := s.NewWorkloadIdentityCredentials(WorkloadIdentityConfig{
		OIDCOptions: cfg.OIDCOptions,
		SubjectTokenProvider: func(context.Context) (string, error) {
			data, err := os.ReadFile(tokenPath)
			if err != nil {
				return "", fmt.Errorf("sdkcore: read workload identity token file %q: %w", tokenPath, err)
			}
			subject := strings.TrimSpace(string(data))
			if subject == "" {
				return "", &AuthenticationError{
					Message: fmt.Sprintf("workload identity token file %q is empty", tokenPath),
				}
			}
			return subject, nil
		},
	})
	if err != nil {
		return nil, err
	}
	return &WorkloadIdentityFileCredentials{inner: inner}, nil
}

// Token returns a fresh CAS access token, re-reading the projected token file on refresh.
func (c *WorkloadIdentityFileCredentials) Token(ctx context.Context) (AccessToken, error) {
	return c.inner.Token(ctx)
}
