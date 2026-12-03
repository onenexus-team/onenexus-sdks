using System;
using System.Collections.Generic;
using System.Net.Http;
using System.Threading.Tasks;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using OneNexus.Sdk.Cas.Support;
using OneNexus.Sdk.Cas.Support.Models;
using OneNexus.Sdk.Core;
using OneNexus.Sdk.Tests;

namespace OneNexus.Sdk.Cas.Support.Tests;

[TestClass]
public sealed class CasSupportContractTests
{
    [TestMethod]
    public async Task ListsTenantsWithoutFilters()
    {
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            Assert.AreEqual("{}", await request.Content!.ReadAsStringAsync(ct));
            return TestHandler.Json("{}");
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasSupportClient client = sdk.CreateCasSupportClient(WireTests.Token(), WireTests.Origin);
        await client.ListTenantsAsync();
    }

    [TestMethod]
    public async Task ResolvesCatalogCasFallbackAndExplicitSupportOverride()
    {
        Uri? seen = null;
        using var http = new HttpClient(new TestHandler((request, _) =>
        {
            seen = request.RequestUri;
            return Task.FromResult(TestHandler.Json("{}"));
        }));

        var casStaging = new Uri("https://auth.staging.example.test");
        using var fallbackSdk = new OneNexusSdk(new OneNexusSdkOptions
        {
            HttpClient = http,
            Endpoints = ServiceCatalog.Create().With("cas", casStaging),
        });
        await fallbackSdk.CreateCasSupportClient(WireTests.Token()).ListTenantsAsync();
        Assert.AreEqual(new Uri(casStaging, "/support-api/ListTenants"), seen);

        var supportStaging = new Uri("https://support.staging.example.test");
        using var overrideSdk = new OneNexusSdk(new OneNexusSdkOptions
        {
            HttpClient = http,
            Endpoints = ServiceCatalog.Create()
                .With("cas", casStaging)
                .With(CasSupportClient.ServiceName, supportStaging),
        });
        await overrideSdk.CreateCasSupportClient(WireTests.Token()).ListTenantsAsync();
        Assert.AreEqual(new Uri(supportStaging, "/support-api/ListTenants"), seen);
    }

    [TestMethod]
    [DataRow("""{"data":{"tenantId":"0193fabc-1234-7def-abcd-1234567890aa","displayName":"Acme Inc","status":"Maintenance","createdAt":"2026-05-13T10:00:00Z"}}""", DisplayName = "Unrecognized enum name")]
    [DataRow("""{"data":{"tenantId":"0193fabc-1234-7def-abcd-1234567890aa","displayName":"Acme Inc","status":null,"createdAt":"2026-05-13T10:00:00Z"}}""", DisplayName = "Explicit null enum")]
    [DataRow("""{"data":{"tenantId":"0193fabc-1234-7def-abcd-1234567890aa","displayName":"Acme Inc","createdAt":"2026-05-13T10:00:00Z"}}""", DisplayName = "Omitted required enum")]
    [DataRow("""{"data":{"tenantId":"0193fabc-1234-7def-abcd-1234567890aa","displayName":"Acme Inc","status":"98","createdAt":"2026-05-13T10:00:00Z"}}""", DisplayName = "Unnamed numeric enum string")]
    [DataRow("""{"data":{"tenantId":"0193fabc-1234-7def-abcd-1234567890aa","displayName":"Acme Inc","status":"0","createdAt":"2026-05-13T10:00:00Z"}}""", DisplayName = "Numeric zero string")]
    [DataRow("""{"data":{"tenantId":"0193fabc-1234-7def-abcd-1234567890aa","displayName":"Acme Inc","status":0,"createdAt":"2026-05-13T10:00:00Z"}}""", DisplayName = "JSON integer enum value")]
    [DataRow("""{"data":{"tenantId":"0193fabc-1234-7def-abcd-1234567890aa","displayName":"Acme Inc","status":"Suspended, Provisioning","createdAt":"2026-05-13T10:00:00Z"}}""", DisplayName = "Comma-combined flag list")]
    [DataRow("""{"data":{"tenantId":"0193fabc-1234-7def-abcd-1234567890aa","displayName":"Acme Inc","status":"active","createdAt":"2026-05-13T10:00:00Z"}}""", DisplayName = "Wrong-case wire string")]
    public async Task RejectsInvalidOrMissingRequiredEnumValue(string payload)
    {
        using var http = new HttpClient(new TestHandler((_, _) => Task.FromResult(TestHandler.Json(payload))));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasSupportClient client = sdk.CreateCasSupportClient(WireTests.Token(), WireTests.Origin);

        await Assert.ThrowsExactlyAsync<InvalidOperationException>(() =>
            client.DescribeTenantAsync(new DescribeTenantRequest
            {
                TenantId = Guid.Parse("0193fabc-1234-7def-abcd-1234567890aa"),
            }));
    }

    [TestMethod]
    [DataRow("Active", TenantStatus.Active)]
    [DataRow("Suspended", TenantStatus.Suspended)]
    [DataRow("Provisioning", TenantStatus.Provisioning)]
    [DataRow("Deleted", TenantStatus.Deleted)]
    public async Task AcceptsDefinedRequiredEnumValues(string wireStatus, TenantStatus expected)
    {
        string payload = $$$"""{"data":{"tenantId":"0193fabc-1234-7def-abcd-1234567890aa","displayName":"Acme Inc","status":"{{{wireStatus}}}","createdAt":"2026-05-13T10:00:00Z"}}""";
        using var http = new HttpClient(new TestHandler((_, _) => Task.FromResult(TestHandler.Json(payload))));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasSupportClient client = sdk.CreateCasSupportClient(WireTests.Token(), WireTests.Origin);

        DescribeTenantResponse response = await client.DescribeTenantAsync(new DescribeTenantRequest
        {
            TenantId = Guid.Parse("0193fabc-1234-7def-abcd-1234567890aa"),
        });

        Assert.AreEqual(expected, response.Data.Status);
    }

    public static IEnumerable<object[]> Operations => WireTests.Operations("cas-support");

    [TestMethod]
    [DynamicData(nameof(Operations))]
    public async Task SendsContractRequest(string operation, string path, bool keyed, bool noContent) =>
        await WireTests.ExerciseAsync(
            sdk => sdk.CreateCasSupportClient(WireTests.Token(), WireTests.Origin),
            operation,
            path,
            keyed,
            noContent,
            WireTests.MinimalResponseJson("cas-support", path));
}
