from __future__ import annotations
from collections.abc import Callable
from dataclasses import dataclass, field
from kiota_abstractions.base_request_builder import BaseRequestBuilder
from kiota_abstractions.base_request_configuration import RequestConfiguration
from kiota_abstractions.default_query_parameters import QueryParameters
from kiota_abstractions.get_path_parameters import get_path_parameters
from kiota_abstractions.method import Method
from kiota_abstractions.request_adapter import RequestAdapter
from kiota_abstractions.request_information import RequestInformation
from kiota_abstractions.request_option import RequestOption
from kiota_abstractions.serialization import Parsable, ParsableFactory
from typing import Any, Optional, TYPE_CHECKING, Union
from warnings import warn

if TYPE_CHECKING:
    from ...models.change_confirmation_response import ChangeConfirmationResponse
    from ...models.connect_tenant_directory_request import ConnectTenantDirectoryRequest
    from ...models.problem_details import ProblemDetails
    from ...models.validation_problem_details import ValidationProblemDetails

class ConnectTenantDirectoryRequestBuilder(BaseRequestBuilder):
    """
    Builds and executes requests for operations under /api/ConnectTenantDirectory
    """
    def __init__(self,request_adapter: RequestAdapter, path_parameters: Union[str, dict[str, Any]]) -> None:
        """
        Instantiates a new ConnectTenantDirectoryRequestBuilder and sets the default values.
        param path_parameters: The raw url or the url-template parameters for the request.
        param request_adapter: The request adapter to use to execute the requests.
        Returns: None
        """
        super().__init__(request_adapter, "{+baseurl}/api/ConnectTenantDirectory", path_parameters)
    
    async def post(self,body: ConnectTenantDirectoryRequest, request_configuration: Optional[RequestConfiguration[QueryParameters]] = None) -> Optional[ChangeConfirmationResponse]:
        """
        The caller must be an active owner of an active tenant whose rule is"any method". `Connect` and `ConnectAndRequire` need a tenantwith no directory, `Replace` one with a directory, which itreplaces and whose pins it clears, and `Require` the connecteddirectory's provider. The change is confirmed on CAS's page at`continueAt`, with the caller's passkey or an emailed code, then asign-in at the provider with its account picker: a company account,never a personal one, and for `Require` the identity pinned on thecaller in the connected directory. That sign-in names the directory andpins the caller's identity. Every owner is emailed.
        param body: Request body for `POST /api/ConnectTenantDirectory`.
        param request_configuration: Configuration for the request such as headers, query parameters, and middleware options.
        Returns: Optional[ChangeConfirmationResponse]
        """
        if body is None:
            raise TypeError("body cannot be null.")
        request_info = self.to_post_request_information(
            body, request_configuration
        )
        from ...models.problem_details import ProblemDetails
        from ...models.validation_problem_details import ValidationProblemDetails

        error_mapping: dict[str, type[ParsableFactory]] = {
            "400": ValidationProblemDetails,
            "401": ProblemDetails,
            "403": ProblemDetails,
            "409": ProblemDetails,
            "429": ProblemDetails,
            "503": ProblemDetails,
        }
        if not self.request_adapter:
            raise Exception("Http core is null") 
        from ...models.change_confirmation_response import ChangeConfirmationResponse

        return await self.request_adapter.send_async(request_info, ChangeConfirmationResponse, error_mapping)
    
    def to_post_request_information(self,body: ConnectTenantDirectoryRequest, request_configuration: Optional[RequestConfiguration[QueryParameters]] = None) -> RequestInformation:
        """
        The caller must be an active owner of an active tenant whose rule is"any method". `Connect` and `ConnectAndRequire` need a tenantwith no directory, `Replace` one with a directory, which itreplaces and whose pins it clears, and `Require` the connecteddirectory's provider. The change is confirmed on CAS's page at`continueAt`, with the caller's passkey or an emailed code, then asign-in at the provider with its account picker: a company account,never a personal one, and for `Require` the identity pinned on thecaller in the connected directory. That sign-in names the directory andpins the caller's identity. Every owner is emailed.
        param body: Request body for `POST /api/ConnectTenantDirectory`.
        param request_configuration: Configuration for the request such as headers, query parameters, and middleware options.
        Returns: RequestInformation
        """
        if body is None:
            raise TypeError("body cannot be null.")
        request_info = RequestInformation(Method.POST, self.url_template, self.path_parameters)
        request_info.configure(request_configuration)
        request_info.headers.try_add("Accept", "application/json")
        request_info.set_content_from_parsable(self.request_adapter, "application/json", body)
        return request_info
    
    def with_url(self,raw_url: str) -> ConnectTenantDirectoryRequestBuilder:
        """
        Returns a request builder with the provided arbitrary URL. Using this method means any other path or query parameters are ignored.
        param raw_url: The raw URL to use for the request builder.
        Returns: ConnectTenantDirectoryRequestBuilder
        """
        if raw_url is None:
            raise TypeError("raw_url cannot be null.")
        return ConnectTenantDirectoryRequestBuilder(self.request_adapter, raw_url)
    
    @dataclass
    class ConnectTenantDirectoryRequestBuilderPostRequestConfiguration(RequestConfiguration[QueryParameters]):
        """
        Configuration for the request such as headers, query parameters, and middleware options.
        """
        warn("This class is deprecated. Please use the generic RequestConfiguration class generated by the generator.", DeprecationWarning)
    

