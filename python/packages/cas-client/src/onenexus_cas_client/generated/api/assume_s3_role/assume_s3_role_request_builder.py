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
    from ...models.assume_s3_role_request import AssumeS3RoleRequest
    from ...models.assume_s3_role_response import AssumeS3RoleResponse
    from ...models.problem_details import ProblemDetails

class AssumeS3RoleRequestBuilder(BaseRequestBuilder):
    """
    Builds and executes requests for operations under /api/AssumeS3Role
    """
    def __init__(self,request_adapter: RequestAdapter, path_parameters: Union[str, dict[str, Any]]) -> None:
        """
        Instantiates a new AssumeS3RoleRequestBuilder and sets the default values.
        param path_parameters: The raw url or the url-template parameters for the request.
        param request_adapter: The request adapter to use to execute the requests.
        Returns: None
        """
        super().__init__(request_adapter, "{+baseurl}/api/AssumeS3Role", path_parameters)
    
    async def post(self,body: AssumeS3RoleRequest, request_configuration: Optional[RequestConfiguration[QueryParameters]] = None) -> Optional[AssumeS3RoleResponse]:
        """
        CAS authorizes the requested role before issuing credentials. Use thereturned access key, secret, and session token for S3 requests until`expiration`; never persist or share the temporary secret. Everyregional CAS serves this operation too, from its region's storage: aperson or service client may call any of them, and a workload callsits own region's.
        param body: Request body for `AssumeS3Role`.
        param request_configuration: Configuration for the request such as headers, query parameters, and middleware options.
        Returns: Optional[AssumeS3RoleResponse]
        """
        if body is None:
            raise TypeError("body cannot be null.")
        request_info = self.to_post_request_information(
            body, request_configuration
        )
        from ...models.problem_details import ProblemDetails

        error_mapping: dict[str, type[ParsableFactory]] = {
            "400": ProblemDetails,
            "401": ProblemDetails,
            "403": ProblemDetails,
            "404": ProblemDetails,
            "503": ProblemDetails,
        }
        if not self.request_adapter:
            raise Exception("Http core is null") 
        from ...models.assume_s3_role_response import AssumeS3RoleResponse

        return await self.request_adapter.send_async(request_info, AssumeS3RoleResponse, error_mapping)
    
    def to_post_request_information(self,body: AssumeS3RoleRequest, request_configuration: Optional[RequestConfiguration[QueryParameters]] = None) -> RequestInformation:
        """
        CAS authorizes the requested role before issuing credentials. Use thereturned access key, secret, and session token for S3 requests until`expiration`; never persist or share the temporary secret. Everyregional CAS serves this operation too, from its region's storage: aperson or service client may call any of them, and a workload callsits own region's.
        param body: Request body for `AssumeS3Role`.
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
    
    def with_url(self,raw_url: str) -> AssumeS3RoleRequestBuilder:
        """
        Returns a request builder with the provided arbitrary URL. Using this method means any other path or query parameters are ignored.
        param raw_url: The raw URL to use for the request builder.
        Returns: AssumeS3RoleRequestBuilder
        """
        if raw_url is None:
            raise TypeError("raw_url cannot be null.")
        return AssumeS3RoleRequestBuilder(self.request_adapter, raw_url)
    
    @dataclass
    class AssumeS3RoleRequestBuilderPostRequestConfiguration(RequestConfiguration[QueryParameters]):
        """
        Configuration for the request such as headers, query parameters, and middleware options.
        """
        warn("This class is deprecated. Please use the generic RequestConfiguration class generated by the generator.", DeprecationWarning)
    

