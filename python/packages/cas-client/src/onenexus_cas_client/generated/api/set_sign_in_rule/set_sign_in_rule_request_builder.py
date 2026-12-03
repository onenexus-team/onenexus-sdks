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
    from ...models.problem_details import ProblemDetails
    from ...models.set_sign_in_rule_request import SetSignInRuleRequest
    from ...models.validation_problem_details import ValidationProblemDetails

class SetSignInRuleRequestBuilder(BaseRequestBuilder):
    """
    Builds and executes requests for operations under /api/SetSignInRule
    """
    def __init__(self,request_adapter: RequestAdapter, path_parameters: Union[str, dict[str, Any]]) -> None:
        """
        Instantiates a new SetSignInRuleRequestBuilder and sets the default values.
        param path_parameters: The raw url or the url-template parameters for the request.
        param request_adapter: The request adapter to use to execute the requests.
        Returns: None
        """
        super().__init__(request_adapter, "{+baseurl}/api/SetSignInRule", path_parameters)
    
    async def post(self,body: SetSignInRuleRequest, request_configuration: Optional[RequestConfiguration[QueryParameters]] = None) -> Optional[ChangeConfirmationResponse]:
        """
        Only `Any`, and only from a tenant whose rule is its directory; thedirectory stays connected and its pins stay. Anyone who can sign in tothe tenant's users then opens it, for as long as the rule lasts and thehour its access tokens keep working. Confirmed at `continueAt`through the directory, as the identity pinned on the caller. Every owneris emailed.
        param body: Request body for `POST /api/SetSignInRule`.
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
    
    def to_post_request_information(self,body: SetSignInRuleRequest, request_configuration: Optional[RequestConfiguration[QueryParameters]] = None) -> RequestInformation:
        """
        Only `Any`, and only from a tenant whose rule is its directory; thedirectory stays connected and its pins stay. Anyone who can sign in tothe tenant's users then opens it, for as long as the rule lasts and thehour its access tokens keep working. Confirmed at `continueAt`through the directory, as the identity pinned on the caller. Every owneris emailed.
        param body: Request body for `POST /api/SetSignInRule`.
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
    
    def with_url(self,raw_url: str) -> SetSignInRuleRequestBuilder:
        """
        Returns a request builder with the provided arbitrary URL. Using this method means any other path or query parameters are ignored.
        param raw_url: The raw URL to use for the request builder.
        Returns: SetSignInRuleRequestBuilder
        """
        if raw_url is None:
            raise TypeError("raw_url cannot be null.")
        return SetSignInRuleRequestBuilder(self.request_adapter, raw_url)
    
    @dataclass
    class SetSignInRuleRequestBuilderPostRequestConfiguration(RequestConfiguration[QueryParameters]):
        """
        Configuration for the request such as headers, query parameters, and middleware options.
        """
        warn("This class is deprecated. Please use the generic RequestConfiguration class generated by the generator.", DeprecationWarning)
    

