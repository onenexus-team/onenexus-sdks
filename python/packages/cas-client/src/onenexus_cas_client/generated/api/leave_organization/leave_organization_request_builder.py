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
    from ...models.leave_organization_request import LeaveOrganizationRequest
    from ...models.problem_details import ProblemDetails
    from ...models.validation_problem_details import ValidationProblemDetails

class LeaveOrganizationRequestBuilder(BaseRequestBuilder):
    """
    Builds and executes requests for operations under /api/LeaveOrganization
    """
    def __init__(self,request_adapter: RequestAdapter, path_parameters: Union[str, dict[str, Any]]) -> None:
        """
        Instantiates a new LeaveOrganizationRequestBuilder and sets the default values.
        param path_parameters: The raw url or the url-template parameters for the request.
        param request_adapter: The request adapter to use to execute the requests.
        Returns: None
        """
        super().__init__(request_adapter, "{+baseurl}/api/LeaveOrganization", path_parameters)
    
    async def post(self,body: LeaveOrganizationRequest, request_configuration: Optional[RequestConfiguration[QueryParameters]] = None) -> Optional[ChangeConfirmationResponse]:
        """
        Only from a tenant under `organizationId`, the organization theowner saw it under. Leaving clears every directory link in the tenant,and anyone who can sign in to its users then opens it, for as long as itstays out and the hour its access tokens keep working. Confirmed at`continueAt` through the organization's directory, as the identitypinned on the caller. Every owner of the tenant and every admin of theorganization is emailed. An organization's admins cannot take a tenantout; only its owners can.
        param body: Request body for `POST /api/LeaveOrganization`: the organization theowner saw the tenant under, so the change acts only on that one.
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
    
    def to_post_request_information(self,body: LeaveOrganizationRequest, request_configuration: Optional[RequestConfiguration[QueryParameters]] = None) -> RequestInformation:
        """
        Only from a tenant under `organizationId`, the organization theowner saw it under. Leaving clears every directory link in the tenant,and anyone who can sign in to its users then opens it, for as long as itstays out and the hour its access tokens keep working. Confirmed at`continueAt` through the organization's directory, as the identitypinned on the caller. Every owner of the tenant and every admin of theorganization is emailed. An organization's admins cannot take a tenantout; only its owners can.
        param body: Request body for `POST /api/LeaveOrganization`: the organization theowner saw the tenant under, so the change acts only on that one.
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
    
    def with_url(self,raw_url: str) -> LeaveOrganizationRequestBuilder:
        """
        Returns a request builder with the provided arbitrary URL. Using this method means any other path or query parameters are ignored.
        param raw_url: The raw URL to use for the request builder.
        Returns: LeaveOrganizationRequestBuilder
        """
        if raw_url is None:
            raise TypeError("raw_url cannot be null.")
        return LeaveOrganizationRequestBuilder(self.request_adapter, raw_url)
    
    @dataclass
    class LeaveOrganizationRequestBuilderPostRequestConfiguration(RequestConfiguration[QueryParameters]):
        """
        Configuration for the request such as headers, query parameters, and middleware options.
        """
        warn("This class is deprecated. Please use the generic RequestConfiguration class generated by the generator.", DeprecationWarning)
    

