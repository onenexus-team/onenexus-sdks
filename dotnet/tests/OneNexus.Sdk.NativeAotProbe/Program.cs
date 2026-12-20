using System;
using System.Collections.Generic;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.IdentityModel.Tokens;
using OneNexus.Sdk.Cas;
using OneNexus.Sdk.Cas.Models;
using OneNexus.Sdk.Chronicle;
using OneNexus.Sdk.Chronicle.Models;
using OneNexus.Sdk.Core;
using OneNexus.Sdk.MLOps;
using OneNexus.Sdk.MLOps.Models;
using OneNexus.Sdk.Tests;

namespace OneNexus.Sdk.NativeAotProbe;

internal static class Program
{
    private static readonly Uri Issuer = new Uri("https://auth.example.test");
    private static readonly Uri ChronicleOrigin = new Uri("https://chronicle.example.test");
    private static readonly Uri MLOpsOrigin = new Uri("https://mlops.example.test");

    private static async Task Main()
    {
        if (RuntimeFeature.IsDynamicCodeSupported || JsonSerializer.IsReflectionEnabledByDefault)
        {
            throw new InvalidOperationException("Run the Native AOT executable with reflection-based JSON disabled.");
        }

        using var http = new HttpClient(new TestHandler(RespondAsync));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions
        {
            HttpClient = http,
            MaxRetries = 0,
            Endpoints = ServiceCatalog.Create()
                .With(CasClient.ServiceName, Issuer)
                .With(ChronicleClient.ServiceName, ChronicleOrigin)
                .With(MLOpsClient.ServiceName, MLOpsOrigin),
        });
        var oidc = new OidcOptions { ClientId = "native-cli" };
        var expired = new TokenGrant(new AccessToken("expired", DateTimeOffset.UnixEpoch)) { RefreshToken = "before" };
        TokenGrantCredentials credentials = sdk.CreateTokenGrantCredentials(expired, oidc);
        CasClient cas = sdk.CreateCasClient(credentials);

        GetPolicyResponse result = await cas.GetPolicyAsync(new GetPolicyRequest { Name = "example", Kind = AuthorizationPolicyKind.TenantManaged });
        if (result.Policy?.Kind != AuthorizationPolicyKind.TenantManaged || result.Policy.Document is null || credentials.Snapshot.RefreshToken != "after")
        {
            throw new InvalidOperationException("Failed to decode the policy or refresh the grant.");
        }
        await cas.PublishPolicyAsync(new PublishPolicyRequest { Name = "example", Document = result.Policy.Document });

        using var rsa = RSA.Create(2048);
        var signingKey = new RsaSecurityKey(rsa) { KeyId = "probe" };
        PrivateKeyJwtCredentials service = sdk.CreatePrivateKeyJwtCredentials(oidc, new SigningCredentials(signingKey, SecurityAlgorithms.RsaSha256));
        CasClient serviceCas = sdk.CreateCasClient(service);
        if ((await serviceCas.ListMyTenantsAsync()).Tenants?.Single().DisplayName != "Example")
        {
            throw new InvalidOperationException("Failed to authenticate with private_key_jwt or read the tenant response.");
        }

        MLOpsClient mlops = sdk.CreateMLOpsClient(credentials);
        // ListAll pages a copy of the request, so the name filter must survive Kiota's native round trip.
        var datasets = new List<string?>();
        await foreach (DatasetSummaryResponse dataset in mlops.ListAllDatasetsAsync(new RpcListDatasetsRequest { Name = "training" }))
        {
            datasets.Add(dataset.Name);
        }
        if (datasets.SingleOrDefault() != "training")
        {
            throw new InvalidOperationException("Failed to read the MLOps dataset pages.");
        }

        ChronicleClient chronicle = sdk.CreateChronicleClient(credentials);
        var auditEvents = new List<string>();
        await foreach (AuditEventSummaryResponse item in chronicle.ListAllAuditEventsAsync(new ListAuditEventsRequest
        {
            From = "2026-12-20T00:00:00Z",
            To = "2026-12-21T00:00:00Z",
            Service = "CAS",
        }))
        {
            auditEvents.Add(item.EventId);
        }
        if (auditEvents.SingleOrDefault() != "01a29220-1a64-7018-bda1-956cff45d659")
        {
            throw new InvalidOperationException("Failed to read Chronicle audit event pages.");
        }
        AuditEventDetailResponse auditDetail = await chronicle.GetAuditEventAsync(new GetAuditEventRequest { EventId = auditEvents[0] });
        if (auditDetail.Outcome != AuditEventOutcome.Success
            || auditDetail.Payload.AdditionalData["roleName"] is not string roleName
            || roleName != "AIOperator")
        {
            throw new InvalidOperationException("Failed to decode Chronicle audit event detail payload.");
        }

        try
        {
            await cas.ListUsersAsync();
            throw new InvalidOperationException("Expected CAS validation error.");
        }
        catch (PlatformException error) when (error.StatusCode == HttpStatusCode.BadRequest
            && error.Code == "invalid_argument" && error.FieldErrors["name"].Single() == "required")
        {
            Console.WriteLine("Native AOT passed for CAS, Chronicle, MLOps, credentials and Problem Details.");
        }
    }

    private static async Task<HttpResponseMessage> RespondAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        switch (request.RequestUri?.AbsolutePath)
        {
            case "/.well-known/openid-configuration":
                return TestHandler.Json("""{"issuer":"https://auth.example.test","token_endpoint":"https://auth.example.test/connect/token"}""");
            case "/connect/token":
                var form = await request.Content!.ReadAsStringAsync(cancellationToken);
                if (form.Contains("refresh_token=before", StringComparison.Ordinal))
                {
                    return TestHandler.Json("""{"access_token":"user","expires_in":3600,"refresh_token":"after"}""");
                }
                if (form.Contains("client_assertion=", StringComparison.Ordinal))
                {
                    return TestHandler.Json("""{"access_token":"service","expires_in":3600}""");
                }
                break;
            case "/api/GetPolicy" when request.Headers.Authorization?.Parameter == "user":
                using (var body = JsonDocument.Parse(await request.Content!.ReadAsStringAsync(cancellationToken)))
                {
                    if (body.RootElement.GetProperty("kind").GetString() == "TenantManaged")
                    {
                        return TestHandler.Json("""{"policy":{"kind":"TenantManaged","status":"Published","document":{"rules":[{"enabled":true}]}}}""");
                    }
                }
                break;
            case "/api/PublishPolicy":
                using (var body = JsonDocument.Parse(await request.Content!.ReadAsStringAsync(cancellationToken)))
                {
                    if (body.RootElement.GetProperty("document").GetProperty("rules")[0].GetProperty("enabled").GetBoolean())
                    {
                        return TestHandler.Json("""{"kind":"TenantManaged","disposition":"Published"}""");
                    }
                }
                break;
            case "/api/ListMyTenants" when request.Headers.Authorization?.Parameter == "service":
                return TestHandler.Json("""{"tenants":[{"displayName":"Example","isOwner":true,"tenantId":"0193fabc-1234-7def-abcd-1234567890ab"}]}""");
            case "/api/v1/DataHub/ListDatasets" when request.Headers.Authorization?.Parameter == "user":
                using (var body = JsonDocument.Parse(await request.Content!.ReadAsStringAsync(cancellationToken)))
                {
                    if (body.RootElement.GetProperty("name").GetString() == "training")
                    {
                        return TestHandler.Json("""{"items":[{"name":"training","status":"READY"}],"total_pages":1}""");
                    }
                }
                break;
            case "/api/ListAuditEvents" when request.Headers.Authorization?.Parameter == "user":
                using (var body = JsonDocument.Parse(await request.Content!.ReadAsStringAsync(cancellationToken)))
                {
                    if (body.RootElement.GetProperty("service").GetString() == "CAS")
                    {
                        return TestHandler.Json("""{"items":[{"eventId":"01a29220-1a64-7018-bda1-956cff45d659","occurredAt":"2026-12-20T06:25:07.172421Z","service":"CAS","region":"global","action":"RemoveRoleAssignment","outcome":"success"}],"nextCursor":null}""");
                    }
                }
                break;
            case "/api/GetAuditEvent" when request.Headers.Authorization?.Parameter == "user":
                using (var body = JsonDocument.Parse(await request.Content!.ReadAsStringAsync(cancellationToken)))
                {
                    if (body.RootElement.GetProperty("eventId").GetString() == "01a29220-1a64-7018-bda1-956cff45d659")
                    {
                        return TestHandler.Json("""{"eventId":"01a29220-1a64-7018-bda1-956cff45d659","occurredAt":"2026-12-20T06:25:07.172421Z","receivedAt":"2026-12-20T07:03:11.004120Z","service":"CAS","region":"global","action":"RemoveRoleAssignment","outcome":"success","schemaVersion":1,"delegatedActors":[],"payload":{"roleName":"AIOperator"}}""");
                    }
                }
                break;
            case "/api/ListUsers":
                return TestHandler.Json("""{"type":"https://onenexus.cloud/errors/invalid-argument","errors":{"name":["required"]}}""",
                    HttpStatusCode.BadRequest, "application/problem+json");
        }
        throw new InvalidOperationException("Unexpected probe request.");
    }
}
